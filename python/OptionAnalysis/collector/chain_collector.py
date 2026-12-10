#!/usr/bin/env python3
"""Hourly option-chain collector for OptionAnalysis.

Snapshots, for each ticker: spot, the next 2 weekly expirations (Friday, or the
actual expiry when Friday is a holiday), and all calls AND puts with strikes
within +/-20% of spot. Appends rows to data/chains/<YYYY-MM-DD>/<TICKER>.csv
(date = snapshot date in ET) and writes data/chains/collector.log.

Data source is pluggable (--source yahoo | etrade [--env sandbox|prod]). Yahoo reuses the
cookie/crumb code from option_analysis.py. E*TRADE uses OAuth 1.0a (etrade_client.py);
subcommands: `authorize` (daily login) and `status`.

Runs on Python 3.9+ (uses the stdlib zoneinfo, or backports.zoneinfo on 3.8).
"""
import argparse
import csv
import datetime as dt
import logging
import logging.handlers
import os
import re
import random
import sys
import time

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8
    from backports.zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)
import option_analysis as oa  # noqa: E402  (reuses cookie/crumb/options access)
sys.path.insert(0, HERE)
import etrade_client as ec  # noqa: E402

UTC = dt.timezone.utc
ET = ZoneInfo('America/New_York')

DEFAULT_TICKERS = list(oa.SCAN_DEFAULT_TICKERS)
DATA_DIR = os.path.join(PROJECT, 'data', 'chains')
STRIKE_WINDOW = 0.20
N_EXPIRATIONS = 2

CSV_FIELDS = [
    'snapshot_utc', 'snapshot_et', 'ticker', 'spot', 'expiry', 'right', 'strike',
    'contract_symbol', 'bid', 'ask', 'mid', 'last', 'last_trade_utc', 'last_trade_et',
    'volume', 'open_interest', 'iv',
    'source', 'quote_time_utc',  # added for multi-source data; quote_time_utc is set by E*TRADE only
]

# NYSE full-day closures (weekdays). Early closes (1:00 PM ET) are listed separately.
MARKET_HOLIDAYS = {
    # 2026
    dt.date(2026, 1, 1), dt.date(2026, 1, 19), dt.date(2026, 2, 16), dt.date(2026, 4, 3),
    dt.date(2026, 5, 25), dt.date(2026, 6, 19), dt.date(2026, 7, 3), dt.date(2026, 9, 7),
    dt.date(2026, 11, 26), dt.date(2026, 12, 25),
    # 2027
    dt.date(2027, 1, 1), dt.date(2027, 1, 18), dt.date(2027, 2, 15), dt.date(2027, 3, 26),
    dt.date(2027, 5, 31), dt.date(2027, 6, 18), dt.date(2027, 7, 5), dt.date(2027, 9, 6),
    dt.date(2027, 11, 25), dt.date(2027, 12, 24), dt.date(2027, 12, 31),  # Dec 31 2027 = New Year's observed
    # 2028
    dt.date(2028, 1, 17), dt.date(2028, 2, 21), dt.date(2028, 4, 14), dt.date(2028, 5, 29),
    dt.date(2028, 6, 19), dt.date(2028, 7, 4), dt.date(2028, 9, 4), dt.date(2028, 11, 23),
    dt.date(2028, 12, 25),
}
EARLY_CLOSE_DAYS = {  # 1:00 PM ET close
    dt.date(2026, 11, 27), dt.date(2026, 12, 24),
    dt.date(2027, 11, 26),
    dt.date(2028, 7, 3), dt.date(2028, 11, 24),
}


def is_trading_day(d):
    return d.weekday() < 5 and d not in MARKET_HOLIDAYS


def market_close_et(d):
    return dt.time(13, 0) if d in EARLY_CLOSE_DAYS else dt.time(16, 0)


def fmt_utc(ts):
    return ts.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def fmt_et(ts):
    return ts.astimezone(ET).isoformat(timespec='seconds')


# ---------------------------------------------------------------- sources

class SourceError(Exception):
    pass


class ChainSource:
    """Interface: start() once per run; expirations(ticker) -> (spot, [unix...]);
    chain(ticker, unix) -> {'calls': [...], 'puts': [...]} with Yahoo-style keys."""
    name = 'base'

    def start(self):
        pass

    def expirations(self, ticker):
        raise NotImplementedError

    def chain(self, ticker, unix):
        raise NotImplementedError


class YahooSource(ChainSource):
    name = 'yahoo'

    def __init__(self, delay=0.6, retries=4):
        self.delay = delay
        self.retries = retries
        self.s = None
        self.crumb = None

    def start(self):
        self.s = oa.new_session()
        self.crumb = oa.get_crumb(self.s)

    def _polite(self):
        time.sleep(self.delay + random.uniform(0, self.delay / 2))

    def _fetch(self, ticker, unix=None):
        """Use oa.fetch_chain; on 429/5xx retry with exponential backoff (and refresh crumb on 401)."""
        last = None
        for attempt in range(self.retries):
            self._polite()
            try:
                return oa.fetch_chain(self.s, ticker, self.crumb, unix)
            except oa.YahooError as e:
                last = e
                msg = str(e)
                if '429' in msg or 'Too Many' in msg or 'HTTP 5' in msg:
                    wait = 5 * (2 ** attempt) + random.uniform(0, 2)
                    logging.warning("%s: Yahoo rate limit/server error, retry in %.0fs (%s)",
                                    ticker, wait, msg[:160])
                    time.sleep(wait)
                    continue
                if '401' in msg or 'Invalid Crumb' in msg:
                    logging.warning("%s: crumb rejected, refreshing session", ticker)
                    self.s = oa.new_session()
                    self.crumb = oa.get_crumb(self.s)
                    continue
                raise SourceError(msg)
        raise SourceError(str(last))

    def expirations(self, ticker):
        base = self._fetch(ticker)
        spot = (base.get('quote') or {}).get('regularMarketPrice')
        return spot, sorted(base.get('expirationDates') or [])

    def chain(self, ticker, unix):
        ch = self._fetch(ticker, unix)
        opt = (ch.get('options') or [{}])[0]
        return {'calls': opt.get('calls') or [], 'puts': opt.get('puts') or []}


class ETradeSource(ChainSource):
    """E*TRADE market data (OAuth 1.0a). Credentials and tokens come from the macOS Keychain
    (consumer key/secret fall back to environment variables); see etrade_client.py.
    --env sandbox uses apisb.etrade.com (canned test data); --env prod uses api.etrade.com."""
    name = 'etrade'

    def __init__(self, env='sandbox', delay=0.35):
        self.env = env
        self.delay = delay
        self.sess = None
        self.calls = 0
        self.retries = 0
        self.quote_info = {}     # ticker -> (quoteStatus, quote dateTimeUTC epoch, ahFlag)

    def start(self):
        try:
            self.sess = ec.OAuthSession(self.env)
            self.sess.renew_and_touch()   # reactivates a token idle > 2 h; raises NeedsAuthorization if expired
        except ec.NeedsAuthorization:
            raise
        except ec.ETradeError as e:
            raise SourceError(str(e))

    def _api(self, path, query=None):
        last = None
        for attempt in range(4):
            time.sleep(self.delay + random.uniform(0, self.delay / 2))
            try:
                self.calls += 1
                return self.sess.api(path, query)
            except ec.NeedsAuthorization:
                raise
            except ec.ETradeError as e:
                last = e
                if 'HTTP 429' in str(e) or 'HTTP 5' in str(e) or 'network error' in str(e):
                    wait = 3 * (2 ** attempt) + random.uniform(0, 1)
                    self.retries += 1
                    logging.warning("%s: E*TRADE rate limit/server error, retry in %.0fs (%s)", path,
                                    wait, str(e)[:120])
                    time.sleep(wait)
                    continue
                raise SourceError(str(e))
        raise SourceError(str(last))

    def expirations(self, ticker):
        q = self._api(f"market/quote/{ticker}", {'detailFlag': 'ALL'})
        qd = ((q.get('QuoteResponse') or {}).get('QuoteData') or [{}])[0]
        allq = qd.get('All') or {}
        spot = allq.get('lastTrade')
        self.quote_info[ticker] = (qd.get('quoteStatus'), qd.get('dateTimeUTC'), qd.get('ahFlag'))
        d = self._api("market/optionexpiredate", {'symbol': ticker, 'expiryType': 'ALL'})
        dates = (d.get('OptionExpireDateResponse') or {}).get('ExpirationDate') or []
        unix = []
        for e in dates:
            try:
                day = dt.date(int(e['year']), int(e['month']), int(e['day']))
            except (KeyError, ValueError, TypeError):
                continue
            unix.append(int(dt.datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()))
        return spot, sorted(set(unix))

    def chain(self, ticker, unix):
        day = dt.datetime.fromtimestamp(unix, UTC).date()
        d = self._api("market/optionchains", {
            'symbol': ticker, 'expiryYear': day.year, 'expiryMonth': day.month, 'expiryDay': day.day,
            'includeWeekly': 'true', 'chainType': 'CALLPUT', 'priceType': 'ALL', 'skipAdjusted': 'true'})
        pairs = (d.get('OptionChainResponse') or {}).get('OptionPair') or []
        calls, puts = [], []
        for pr in pairs:
            for side, out in (('Call', calls), ('Put', puts)):
                c = pr.get(side)
                if c:
                    out.append(self._normalize(c))
        resp = d.get('OptionChainResponse') or {}
        returned = self._selected_expiry(resp.get('SelectedED')) or self._osi_expiry(calls + puts)
        return {'calls': calls, 'puts': puts, 'expiry': returned}

    @staticmethod
    def _selected_expiry(sel):
        if not isinstance(sel, dict):
            return None
        try:
            return dt.date(int(sel['year']), int(sel['month']), int(sel['day']))
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _osi_expiry(contracts):
        """Expiry encoded in an OSI key like 'AAPL--130322C00485000' (YYMMDD)."""
        for c in contracts:
            k = (c.get('contractSymbol') or '').replace('-', '')
            m = re.search(r'(\d{6})[CP]\d{8}$', k)
            if m:
                try:
                    return dt.datetime.strptime(m.group(1), '%y%m%d').date()
                except ValueError:
                    pass
        return None

    @staticmethod
    def _normalize(c):
        """Map an E*TRADE option dict to the Yahoo-style keys the CSV writer uses."""
        greeks = c.get('OptionGreeks') or c.get('optionGreek') or {}
        ts = c.get('timeStamp')
        return {
            'strike': c.get('strikePrice'),
            'contractSymbol': (c.get('osiKey') or '').replace('-', '') or None,
            'bid': c.get('bid'), 'ask': c.get('ask'), 'lastPrice': c.get('lastPrice'),
            'lastTradeDate': None,            # E*TRADE does not return a last-trade time
            'quoteTime': ts,                  # option quote timestamp (epoch seconds)
            'volume': c.get('volume'), 'openInterest': c.get('openInterest'),
            'impliedVolatility': greeks.get('iv'),
        }


SOURCES = {'yahoo': YahooSource, 'etrade': ETradeSource}


# ---------------------------------------------------------------- collection

def next_weekly_expirations(exp_unix, today_et, n=N_EXPIRATIONS):
    """Next n weekly expirations (one per week: Friday, or Thursday in a holiday week),
    on or after today_et."""
    weekly = [w for w in oa.weekly_expirations(exp_unix) if w['date'] >= today_et]
    return weekly[:n]


def contract_rows(contracts, right, ticker, spot, expiry, snap, window, source='yahoo'):
    rows = []
    lo, hi = spot * (1 - window), spot * (1 + window)
    for c in contracts:
        k = c.get('strike')
        k = float(k) if k is not None else None
        if k is None or k < lo or k > hi:
            continue
        bid, ask = oa.bid_ask(c)
        bid, ask = float(bid), float(ask)
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else None
        lt = c.get('lastTradeDate')
        lt_dt = dt.datetime.fromtimestamp(lt, UTC) if lt else None
        rows.append({
            'snapshot_utc': fmt_utc(snap),
            'snapshot_et': fmt_et(snap),
            'ticker': ticker,
            'spot': spot,
            'expiry': expiry.isoformat(),
            'right': right,
            'strike': k,
            'contract_symbol': c.get('contractSymbol'),
            'bid': bid if bid else (0 if c.get('bid') == 0 else None),
            'ask': ask if ask else (0 if c.get('ask') == 0 else None),
            'mid': round(mid, 4) if mid is not None else None,
            'last': c.get('lastPrice'),
            'last_trade_utc': fmt_utc(lt_dt) if lt_dt else None,
            'last_trade_et': fmt_et(lt_dt) if lt_dt else None,
            'volume': c.get('volume'),
            'open_interest': c.get('openInterest'),
            'iv': round(c['impliedVolatility'], 6) if c.get('impliedVolatility') is not None else None,
            'source': source,
            'quote_time_utc': fmt_utc(dt.datetime.fromtimestamp(c['quoteTime'], UTC)) if c.get('quoteTime') else None,
        })
    return rows


def append_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    if not new:
        with open(path, newline='') as f:
            header = next(csv.reader(f), None)
        if header != CSV_FIELDS:   # older file with fewer columns: rewrite once with the current header
            with open(path, newline='') as f:
                old_rows = list(csv.DictReader(f))
            with open(path, 'w', newline='') as f:
                w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                w.writeheader()
                for r in old_rows:
                    r.setdefault('source', 'yahoo')
                    w.writerow({k: r.get(k, '') for k in CSV_FIELDS})
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: ('' if r.get(k) is None else r.get(k)) for k in CSV_FIELDS})


def collect_ticker(src, ticker, snap, window, n_exp):
    spot, exp_unix = src.expirations(ticker)
    spot = float(spot) if spot else spot
    if not spot or not exp_unix:
        raise SourceError("no spot price or no expirations")
    today_et = snap.astimezone(ET).date()
    weekly = next_weekly_expirations(exp_unix, today_et, n_exp)
    if not weekly and getattr(src, 'env', None) == 'sandbox':
        # Sandbox returns canned data with old expiration dates (e.g. 2012/2013): use the listed
        # weekly expirations anyway so the mapping can be exercised.
        weekly = oa.weekly_expirations(exp_unix)[:n_exp]
        if weekly:
            logging.warning("%s: sandbox: no upcoming weekly expiration; using canned past expiration(s) %s",
                            ticker, ', '.join(f"{w['date']:%Y-%m-%d}" for w in weekly))
    if not weekly:
        raise SourceError("no upcoming weekly expiration")
    rows = []
    notes = []
    for w in weekly:
        ch = src.chain(ticker, w['unix'])
        expiry = w['date']
        if ch.get('expiry') and ch['expiry'] != expiry:
            msg = f"{ticker}: requested expiration {expiry:%Y-%m-%d} but the source returned {ch['expiry']:%Y-%m-%d}"
            if getattr(src, 'env', None) == 'sandbox':
                logging.warning("%s (sandbox canned data; recording the returned expiration)", msg)
            else:
                logging.warning(msg)
            expiry = ch['expiry']
        c_rows = contract_rows(ch['calls'], 'C', ticker, spot, expiry, snap, window, src.name)
        p_rows = contract_rows(ch['puts'], 'P', ticker, spot, expiry, snap, window, src.name)
        rows.extend(c_rows)
        rows.extend(p_rows)
        notes.append(f"{expiry:%Y-%m-%d}{'(Thu)' if w.get('holiday_thu') else ''}: "
                     f"{len(c_rows)}C/{len(p_rows)}P")
    return spot, rows, notes


def setup_logging(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    log = logging.getLogger()
    log.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    fh = logging.handlers.RotatingFileHandler(os.path.join(data_dir, 'collector.log'),
                                              maxBytes=2_000_000, backupCount=3)
    fh.setFormatter(fmt)
    log.addHandler(fh)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    log.addHandler(sh)


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Hourly option-chain collector: spot + next 2 weekly expirations, calls and puts "
                    "within +/-20% of spot, appended to data/chains/<ET date>/<TICKER>.csv.")
    p.add_argument('--tickers', nargs='+', metavar='TICKER', default=None,
                   help="tickers to collect (default: " + ' '.join(DEFAULT_TICKERS) + ")")
    p.add_argument('--source', choices=sorted(SOURCES), default='yahoo', help="data source (default: yahoo)")
    p.add_argument('--env', choices=['sandbox', 'prod'], default='sandbox',
                   help="E*TRADE environment, used with --source etrade (default: sandbox; sandbox data is "
                        "canned test data and goes to data/chains_sandbox; prod goes to data/chains_etrade; "
                        "unless --data-dir is given)")
    p.add_argument('--data-dir', default=None,
                   help="output folder (default: data/chains next to the project)")
    p.add_argument('--window', type=float, default=STRIKE_WINDOW,
                   help="strike window as a fraction of spot (default: 0.20)")
    p.add_argument('--expirations', type=int, default=N_EXPIRATIONS,
                   help="number of upcoming weekly expirations (default: 2)")
    p.add_argument('--delay', type=float, default=None,
                   help="base delay between API requests, seconds (default: 0.6 Yahoo, 0.35 E*TRADE)")
    p.add_argument('--force', action='store_true',
                   help="collect even on weekends/market holidays (for tests)")
    p.add_argument('--scheduled', action='store_true',
                   help="launchd mode: also skip outside 9:30-16:00 ET (13:00 on early-close days)")
    return p.parse_args(argv)


def authorize_main(argv):
    p = argparse.ArgumentParser(
        prog='chain_collector.py authorize',
        description="E*TRADE OAuth 1.0a authorization. Step 1 (no --verifier): get a request token, store it in "
                    "the Keychain and print the authorize URL. Open the URL, sign in, accept, and copy the "
                    "verifier code. Step 2: run again with --verifier CODE (or answer the prompt) to store "
                    "today's access token. Access tokens expire at midnight US Eastern.")
    p.add_argument('--env', choices=['sandbox', 'prod'], default='sandbox')
    p.add_argument('--verifier', default=None, help="verifier code shown by E*TRADE after you accept")
    a = p.parse_args(argv)
    try:
        if a.verifier is None and sys.stdin.isatty():
            url, fp = ec.begin_authorization(a.env)
            print(f"Request token {fp} stored (valid 5 minutes).")
            print(f"Open this URL, sign in to E*TRADE, click Accept, and enter the verification code shown on that "
                  f"page (not the 6-digit sign-in security code):\n{url}")
            a.verifier = input("Verifier code: ").strip()
        elif a.verifier is None:
            url, fp = ec.begin_authorization(a.env)
            print(f"Request token {fp} stored in the Keychain (valid 5 minutes).")
            print(f"E*TRADE {a.env} authorize URL (open it, sign in, click Accept, then copy the verification code "
                  f"shown on that page; it is NOT the 6-digit sign-in security code texted/emailed by E*TRADE):\n{url}")
            print(f"Then run: chain_collector.py authorize --env {a.env} --verifier CODE")
            return 0
        fp = ec.complete_authorization(a.env, a.verifier)
        print(f"E*TRADE {a.env} access token stored in the Keychain (valid until midnight ET); "
              f"request token used: {fp}.")
        return 0
    except ec.ETradeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


def status_main(argv):
    p = argparse.ArgumentParser(prog='chain_collector.py status', description="Show E*TRADE credential/token status (no secrets).")
    p.add_argument('--env', choices=['sandbox', 'prod'], default='sandbox')
    a = p.parse_args(argv)
    for k, v in ec.auth_status(a.env).items():
        print(f"{k}: {v}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'authorize':
        return authorize_main(argv[1:])
    if argv and argv[0] == 'status':
        return status_main(argv[1:])
    if argv and argv[0] == 'collect':
        argv = argv[1:]
    a = parse_args(argv)
    if a.data_dir is None:
        # Each source/env gets its own folder so E*TRADE data can never mix into the Yahoo files.
        if a.source == 'etrade':
            a.data_dir = os.path.join(PROJECT, 'data', 'chains_sandbox' if a.env == 'sandbox' else 'chains_etrade')
        else:
            a.data_dir = DATA_DIR
    setup_logging(a.data_dir)
    snap = dt.datetime.now(UTC).replace(microsecond=0)
    now_et = snap.astimezone(ET)
    today_et = now_et.date()

    if not a.force:
        if not is_trading_day(today_et):
            why = 'weekend' if today_et.weekday() >= 5 else 'market holiday'
            logging.info("Skip: %s is a %s (ET).", today_et, why)
            return 0
        if a.scheduled:
            t = now_et.time()
            if t < dt.time(9, 30) or t > market_close_et(today_et):
                logging.info("Skip: %s ET is outside regular hours.", now_et.strftime('%H:%M'))
                return 0

    tickers = [t.upper() for t in (a.tickers or DEFAULT_TICKERS)]
    if a.source == 'yahoo':
        src = YahooSource(delay=a.delay if a.delay is not None else 0.6)
    else:
        src = ETradeSource(env=a.env, delay=a.delay if a.delay is not None else 0.35)
    label = a.source + (f"/{a.env}" if a.source == 'etrade' else '')
    try:
        src.start()
    except ec.NeedsAuthorization as e:
        logging.error("E*TRADE %s needs a new authorization: %s. Run: chain_collector.py authorize --env %s",
                      a.env, str(e)[:200], a.env)
        return 3
    except Exception as e:
        logging.error("Source %s unavailable: %s", label, str(e)[:300])
        return 1

    day_dir = os.path.join(a.data_dir, today_et.isoformat())
    logging.info("Run start: snapshot %s (%s), source=%s, %d tickers", fmt_utc(snap), fmt_et(snap),
                 label, len(tickers))
    t0 = time.time()
    ok, failed, total_rows, total_bytes = 0, [], 0, 0
    for tk in tickers:
        try:
            spot, rows, notes = collect_ticker(src, tk, snap, a.window, a.expirations)
        except ec.NeedsAuthorization as e:
            logging.error("E*TRADE %s token rejected mid-run (%s). Run: chain_collector.py authorize --env %s",
                          a.env, str(e)[:160], a.env)
            return 3
        except Exception as e:
            failed.append(tk)
            logging.error("%s: failed: %s: %s", tk, type(e).__name__, str(e)[:300])
            continue
        path = os.path.join(day_dir, f"{tk}.csv")
        before = os.path.getsize(path) if os.path.exists(path) else 0
        append_csv(path, rows)
        added = os.path.getsize(path) - before
        ok += 1
        total_rows += len(rows)
        total_bytes += added
        qi = getattr(src, 'quote_info', {}).get(tk)
        qtxt = ''
        if qi:
            qt = ''
            if qi[1]:
                try:
                    qt = dt.datetime.fromtimestamp(int(qi[1]), UTC).strftime('%H:%M:%SZ')
                except (TypeError, ValueError, OSError):
                    qt = ''
            qtxt = f", quote {qi[0]} @ {qt} ah={qi[2]}"
        logging.info("%s: spot %.2f%s, %d rows (%s), +%d bytes -> %s", tk, spot, qtxt, len(rows),
                     '; '.join(notes), added, os.path.relpath(path, PROJECT))
    logging.info("Run done: %d ok, %d failed%s, %d rows, +%d bytes, %.1fs", ok, len(failed),
                 f" ({', '.join(failed)})" if failed else '', total_rows, total_bytes, time.time() - t0)
    if hasattr(src, 'calls'):
        logging.info("E*TRADE API calls: %d (%d retries after 429/5xx/network errors)", src.calls, src.retries)
    return 0 if not failed else 2


if __name__ == '__main__':
    sys.exit(main())
