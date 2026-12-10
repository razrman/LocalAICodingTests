#!/usr/bin/env python3
"""Hourly option-chain collector for OptionAnalysis.

Snapshots, for each ticker: spot, the next 2 weekly expirations (Friday, or the
actual expiry when Friday is a holiday), and all calls AND puts with strikes
within +/-20% of spot. Appends rows to data/chains/<YYYY-MM-DD>/<TICKER>.csv
(date = snapshot date in ET) and writes data/chains/collector.log.

Data source is pluggable (--source yahoo | etrade). Yahoo reuses the
cookie/crumb code from option_analysis.py. E*TRADE is a stub.

Runs on Python 3.9+ (uses the stdlib zoneinfo, or backports.zoneinfo on 3.8).
"""
import argparse
import csv
import datetime as dt
import logging
import logging.handlers
import os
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
    """Stub for the E*TRADE API. Credentials come only from environment variables
    (to be filled from Grok Bot's vault at runtime); nothing is stored in files."""
    name = 'etrade'

    def __init__(self):
        self.consumer_key = os.environ.get('ETRADE_CONSUMER_KEY')
        self.consumer_secret = os.environ.get('ETRADE_CONSUMER_SECRET')

    def start(self):
        if not self.consumer_key or not self.consumer_secret:
            raise SourceError("E*TRADE source: set ETRADE_CONSUMER_KEY and ETRADE_CONSUMER_SECRET "
                              "in the environment (not in files).")
        # TODO: OAuth 1.0a. Get a request token (https://api.etrade.com/oauth/request_token),
        # send the user to https://us.etrade.com/e/t/etws/authorize?key=...&token=..., exchange the
        # verifier for an access token (https://api.etrade.com/oauth/access_token), renew with
        # /oauth/renew_access_token (tokens expire at midnight ET), and sign every request.
        raise SourceError("E*TRADE source is not implemented yet (TODO: OAuth 1.0a).")

    def expirations(self, ticker):
        # TODO: GET /v1/market/optionexpiredate?symbol=TICKER and GET /v1/market/quote/TICKER for spot.
        raise NotImplementedError

    def chain(self, ticker, unix):
        # TODO: GET /v1/market/optionchains?symbol=TICKER&expiryYear=..&expiryMonth=..&expiryDay=..
        # &chainType=CALLPUT and map E*TRADE fields to the CSV columns.
        raise NotImplementedError


SOURCES = {'yahoo': YahooSource, 'etrade': ETradeSource}


# ---------------------------------------------------------------- collection

def next_weekly_expirations(exp_unix, today_et, n=N_EXPIRATIONS):
    """Next n weekly expirations (one per week: Friday, or Thursday in a holiday week),
    on or after today_et."""
    weekly = [w for w in oa.weekly_expirations(exp_unix) if w['date'] >= today_et]
    return weekly[:n]


def contract_rows(contracts, right, ticker, spot, expiry, snap, window):
    rows = []
    lo, hi = spot * (1 - window), spot * (1 + window)
    for c in contracts:
        k = c.get('strike')
        if k is None or k < lo or k > hi:
            continue
        bid, ask = oa.bid_ask(c)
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
        })
    return rows


def append_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: ('' if r.get(k) is None else r.get(k)) for k in CSV_FIELDS})


def collect_ticker(src, ticker, snap, window, n_exp):
    spot, exp_unix = src.expirations(ticker)
    if not spot or not exp_unix:
        raise SourceError("no spot price or no expirations")
    today_et = snap.astimezone(ET).date()
    weekly = next_weekly_expirations(exp_unix, today_et, n_exp)
    if not weekly:
        raise SourceError("no upcoming weekly expiration")
    rows = []
    notes = []
    for w in weekly:
        ch = src.chain(ticker, w['unix'])
        c_rows = contract_rows(ch['calls'], 'C', ticker, spot, w['date'], snap, window)
        p_rows = contract_rows(ch['puts'], 'P', ticker, spot, w['date'], snap, window)
        rows.extend(c_rows)
        rows.extend(p_rows)
        notes.append(f"{w['date']:%Y-%m-%d}{'(Thu)' if w.get('holiday_thu') else ''}: "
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
    p.add_argument('--data-dir', default=DATA_DIR, help="output folder (default: data/chains next to the project)")
    p.add_argument('--window', type=float, default=STRIKE_WINDOW,
                   help="strike window as a fraction of spot (default: 0.20)")
    p.add_argument('--expirations', type=int, default=N_EXPIRATIONS,
                   help="number of upcoming weekly expirations (default: 2)")
    p.add_argument('--delay', type=float, default=0.6, help="base delay between Yahoo requests, seconds (default: 0.6)")
    p.add_argument('--force', action='store_true',
                   help="collect even on weekends/market holidays (for tests)")
    p.add_argument('--scheduled', action='store_true',
                   help="launchd mode: also skip outside 9:30-16:00 ET (13:00 on early-close days)")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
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
    src = SOURCES[a.source](delay=a.delay) if a.source == 'yahoo' else SOURCES[a.source]()
    try:
        src.start()
    except Exception as e:
        logging.error("Source %s unavailable: %s", a.source, e)
        return 1

    day_dir = os.path.join(a.data_dir, today_et.isoformat())
    logging.info("Run start: snapshot %s (%s), source=%s, %d tickers", fmt_utc(snap), fmt_et(snap),
                 a.source, len(tickers))
    t0 = time.time()
    ok, failed, total_rows, total_bytes = 0, [], 0, 0
    for tk in tickers:
        try:
            spot, rows, notes = collect_ticker(src, tk, snap, a.window, a.expirations)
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
        logging.info("%s: spot %.2f, %d rows (%s), +%d bytes -> %s", tk, spot, len(rows),
                     '; '.join(notes), added, os.path.relpath(path, PROJECT))
    logging.info("Run done: %d ok, %d failed%s, %d rows, +%d bytes, %.1fs", ok, len(failed),
                 f" ({', '.join(failed)})" if failed else '', total_rows, total_bytes, time.time() - t0)
    return 0 if not failed else 2


if __name__ == '__main__':
    sys.exit(main())
