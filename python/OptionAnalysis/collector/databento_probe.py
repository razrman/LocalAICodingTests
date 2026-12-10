#!/usr/bin/env python3
"""Databento historical-options test (OPRA.PILLAR): price it first, then pull a small test window.

What it does
  1. Reads the API key from the macOS Keychain (item databento-api-key, account optionanalysis);
     falls back to the DATABENTO_API_KEY environment variable. Never prints it.
  2. For each ticker/week, downloads the OPRA instrument definitions (parent symbology TICKER.OPT,
     one day per week, cached in data/databento/definitions/) and picks the contracts to pull:
     calls AND puts with strikes within +/-20% of the previous close and the nearest 2 weekly
     expirations (Friday, or Thursday in a holiday week), per trading day.
  3. ALWAYS prices every request with metadata.get_cost (free) first, prints the estimate, and refuses
     to download when the total exceeds --max-cost (default $5.00).
  4. Pulls cbbo-1m (consolidated NBBO per minute, $2/GB) and/or ohlcv-1h (trade bars, $600/GB) with
     explicit raw symbols (so only the chosen strikes are billed), caches the raw files in
     data/databento/raw/ (a re-run never pays twice) and writes CSVs:
       data/chains_databento/<date>/<TICKER>.csv   same columns as the collector (source=databento),
            one row per contract per snapshot time (default 9:45, 10:30, 11:30, 12:30, 13:30, 14:30,
            15:30, 15:55 ET): bid/ask = last cbbo-1m record at or before that time (forward-filled).
       data/chains_databento_ohlcv1h/<date>/<TICKER>.csv   hourly trade bars (no bid/ask).
  --estimate-only prices the whole job (default 2025-12-10..2026-12-09, 12 tickers, both schemas)
  without downloading any bar data: definitions are priced on the same sampled weeks and scaled (exact with --exact); bar cost is
  measured on a sample of weeks (--sample-weeks, default 4; --exact uses every week) and extrapolated.

Examples
  collector/databento_probe.py --check
  collector/databento_probe.py --estimate-only
  collector/databento_probe.py --date 2026-12-04 --tickers TSLA --schema cbbo-1m --max-cost 5
  collector/databento_probe.py --selftest            # offline test with a fake client

Not provided by cbbo-1m: volume, open interest, IV (columns left empty). Spot at each snapshot is
approximated from Yahoo 1-hour bars (linear within the bar); strike selection uses the prior close.
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
import warnings

warnings.filterwarnings('ignore', message='Discarding nonzero nanoseconds')

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8
    from backports.zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)
sys.path.insert(0, HERE)
import option_analysis as oa  # noqa: E402
import chain_collector as cc  # noqa: E402

UTC = dt.timezone.utc
ET = ZoneInfo('America/New_York')
DATASET = 'OPRA.PILLAR'
KEY_SERVICE = 'databento-api-key'
KEY_ACCOUNT = 'optionanalysis'
DATA = os.path.join(PROJECT, 'data')
DB_DIR = os.path.join(DATA, 'databento')
OUT_CBBO = os.path.join(DATA, 'chains_databento')
OUT_OHLCV = os.path.join(DATA, 'chains_databento_ohlcv1h')
SNAP_TIMES = [(9, 45), (10, 30), (11, 30), (12, 30), (13, 30), (14, 30), (15, 30), (15, 55)]
SPCX_OPTIONS_START = dt.date(2026, 6, 16)
MAX_SYMBOLS = 2000                       # per request (Databento limit)
FULL_START, FULL_END = dt.date(2025, 12, 10), dt.date(2026, 12, 9)
OSI_RE = re.compile(r'^(\S+)\s*(\d{6})([CP])(\d{8})$')
# Per-GB list prices (for reference only; metadata.get_cost is authoritative and honors plans/credits)
LIST_PRICE_PER_GB = {'cbbo-1m': 2.0, 'ohlcv-1h': 600.0, 'definition': 5.0}

# NYSE closures for the 2025-12..2026-12 test year on top of chain_collector's 2026+ table
HOLIDAYS = set(cc.MARKET_HOLIDAYS) | {dt.date(2025, 12, 25)} | {
    # 2024-2025 NYSE holidays (the collector list starts in 2026)
    dt.date(2024, 12, 25), dt.date(2025, 1, 1), dt.date(2025, 1, 9), dt.date(2025, 1, 20), dt.date(2025, 2, 17),
    dt.date(2025, 4, 18), dt.date(2025, 5, 26), dt.date(2025, 6, 19), dt.date(2025, 7, 4), dt.date(2025, 9, 1),
    dt.date(2025, 11, 27)}
EARLY_CLOSE = set(cc.EARLY_CLOSE_DAYS) | {dt.date(2025, 12, 24)}


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- key handling

def keychain_key():
    if sys.platform != 'darwin':
        return None
    r = subprocess.run(['security', 'find-generic-password', '-a', KEY_ACCOUNT, '-s', KEY_SERVICE, '-w'],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def get_api_key():
    key = keychain_key() or os.environ.get('DATABENTO_API_KEY', '').strip()
    if not key:
        raise SystemExit(f"No Databento key: add Keychain item {KEY_SERVICE} (account {KEY_ACCOUNT}) "
                         "or set DATABENTO_API_KEY.")
    return key


def store_key(path):
    """Store the key from a file (or $DATABENTO_API_KEY) in the Keychain; optionally delete the file."""
    key = open(path).read().strip() if path else os.environ.get('DATABENTO_API_KEY', '').strip()
    if not key:
        raise SystemExit("no key found in the file / DATABENTO_API_KEY")
    import etrade_client as ec
    ec.kc_set(KEY_SERVICE, key, comment='Databento API key (OptionAnalysis)')
    log(f"Keychain item {KEY_SERVICE} stored ({len(key)} chars).")


# ---------------------------------------------------------------- calendar

def is_trading_day(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def trading_days(a, b):
    d = a
    out = []
    while d <= b:
        if is_trading_day(d):
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def et_to_utc(day, hh, mm):
    return dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=ET).astimezone(UTC)


def week_key(d):
    return oa.week_monday(d)


# ---------------------------------------------------------------- spot prices (Yahoo, free)

class YahooSpots:
    """Prior close per day (strike selection) and approximate intraday spot from 1h bars."""
    UA = {'User-Agent': 'Mozilla/5.0 (OptionAnalysis databento probe)'}

    def __init__(self):
        self.daily = {}
        self.hourly = {}

    def _chart(self, ticker, interval, start, end):
        p1 = int(dt.datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp()) - 5 * 86400
        p2 = int(dt.datetime(end.year, end.month, end.day, tzinfo=UTC).timestamp()) + 3 * 86400
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?period1={p1}&period2={p2}"
               f"&interval={interval}&includePrePost=false")
        last = None
        for attempt in range(4):
            try:
                req = urllib.request.Request(url, headers=self.UA)
                with urllib.request.urlopen(req, timeout=30) as r:
                    j = json.load(r)
                res = j['chart']['result'][0]
                q = res['indicators']['quote'][0]
                return res.get('timestamp') or [], q
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"Yahoo chart {ticker} {interval} failed: {type(last).__name__}")

    def load_daily(self, ticker, start, end):
        if ticker in self.daily:
            return
        ts, q = self._chart(ticker, '1d', start, end)
        m = {}
        for t, c in zip(ts, q.get('close') or []):
            if c is not None:
                m[dt.datetime.fromtimestamp(t, UTC).astimezone(ET).date()] = float(c)
        self.daily[ticker] = m

    def prior_close(self, ticker, day, start, end):
        self.load_daily(ticker, start, end)
        ds = [d for d in self.daily[ticker] if d < day]
        return self.daily[ticker][max(ds)] if ds else None

    def load_hourly(self, ticker, start, end):
        if ticker in self.hourly:
            return
        ts, q = self._chart(ticker, '60m', start, end)
        bars = []
        for i, t in enumerate(ts):
            o, c = (q.get('open') or [None] * len(ts))[i], (q.get('close') or [None] * len(ts))[i]
            if o is not None and c is not None:
                bars.append((dt.datetime.fromtimestamp(t, UTC), float(o), float(c)))
        if bars and bars[0][0].date() > start:      # 1h bars do not cover the whole range: ignore them
            bars = []
        self.hourly[ticker] = bars

    def spot_at(self, ticker, t_utc, start, end):
        """Linear between a 1h bar's open and close; falls back to the daily close of that day, then the prior close."""
        try:
            self.load_hourly(ticker, start, end)
        except Exception:  # noqa: BLE001  (Yahoo 1h history only reaches back ~730 days; use daily)
            self.hourly[ticker] = []
        for s, o, c in self.hourly[ticker]:
            length = min(60.0, max(1.0, (et_to_utc(s.astimezone(ET).date(), 16, 0) - s).total_seconds() / 60))
            if s <= t_utc < s + dt.timedelta(minutes=60):
                f = min(1.0, (t_utc - s).total_seconds() / 60 / length)
                return round(o + (c - o) * f, 4)
        self.load_daily(ticker, start, end)
        d = t_utc.astimezone(ET).date()
        if d in self.daily[ticker]:
            return round(self.daily[ticker][d], 4)          # that day's close
        return None


# ---------------------------------------------------------------- Databento helpers

def retry(fn, tries=3, wait=2.0):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            msg = str(e)
            if any(x in msg for x in ('401', '403', '422', 'symbology', 'invalid')) and 'rate' not in msg.lower():
                break
            time.sleep(wait * (i + 1))
    raise last


def pmap(fn, items, workers=1):
    """Run free metadata calls (sequential by default: Databento stalls under concurrent requests)."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, items))


def quote_cost(client, start, end, symbols, schema, stype_in='raw_symbol'):
    return float(retry(lambda: client.metadata.get_cost(dataset=DATASET, start=start, end=end, symbols=symbols,
                                                        schema=schema, stype_in=stype_in)))


def quote(client, start, end, symbols, schema, stype_in='raw_symbol'):
    """Free metadata calls: cost in USD, record count and billable bytes for one request."""
    kw = dict(dataset=DATASET, start=start, end=end, symbols=symbols, schema=schema, stype_in=stype_in)
    cost = retry(lambda: client.metadata.get_cost(**kw))
    nrec = retry(lambda: client.metadata.get_record_count(**kw))
    nbytes = retry(lambda: client.metadata.get_billable_size(**kw))
    return {'cost': float(cost), 'records': int(nrec), 'bytes': int(nbytes)}


def parse_osi(raw):
    m = OSI_RE.match(raw.strip())
    if not m:
        return None
    root, ymd, right, k = m.groups()
    exp = dt.datetime.strptime(ymd, '%y%m%d').date()
    return {'root': root, 'expiry': exp, 'right': right, 'strike': int(k) / 1000.0, 'raw': raw}


def def_path(ticker, day):
    return os.path.join(DB_DIR, 'definitions', ticker, f"{day.isoformat()}.csv")


def def_request(ticker, day):
    s = dt.datetime(day.year, day.month, day.day, tzinfo=UTC)
    return dict(start=s, end=s + dt.timedelta(days=1), symbols=[f"{ticker}.OPT"], schema='definition',
                stype_in='parent')


def load_definitions(ticker, day):
    p = def_path(ticker, day)
    if not os.path.exists(p):
        return None
    with open(p, newline='') as f:
        rows = [parse_osi(r['raw_symbol']) for r in csv.DictReader(f)]
    return [r for r in rows if r and r['root'] == ticker]    # drops adjusted / mini roots


def download_definitions(client, ticker, day):
    req = def_request(ticker, day)
    store = retry(lambda: client.timeseries.get_range(dataset=DATASET, stype_out='instrument_id', **req))
    df = store.to_df()
    syms = sorted(set(str(x) for x in df['raw_symbol'].tolist())) if len(df) else []
    os.makedirs(os.path.dirname(def_path(ticker, day)), exist_ok=True)
    with open(def_path(ticker, day), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['raw_symbol'])
        for s in syms:
            w.writerow([s])
    return len(syms)


def select_for_day(defs, day, spot, window, n_exp):
    """Contracts for `day`: nearest n weekly expirations (>= day), calls+puts, strikes within +/-window."""
    exps = sorted({d['expiry'] for d in defs})
    unix = [int(dt.datetime(e.year, e.month, e.day, tzinfo=UTC).timestamp()) for e in exps]
    weekly = [w for w in oa.weekly_expirations(unix) if w['date'] >= day][:n_exp]
    keep = {w['date'] for w in weekly}
    lo, hi = spot * (1 - window), spot * (1 + window)
    return [d for d in defs if d['expiry'] in keep and lo <= d['strike'] <= hi], sorted(keep)


# ---------------------------------------------------------------- planning

def ticker_days(ticker, start, end):
    s = max(start, SPCX_OPTIONS_START) if ticker == 'SPCX' else start
    return trading_days(s, end) if s <= end else []


def group_weeks(days):
    out = {}
    for d in days:
        out.setdefault(week_key(d), []).append(d)
    return out


def pick_def_day(week_days):
    return week_days[0]


def bar_window(days):
    return et_to_utc(days[0], 9, 30), et_to_utc(days[-1], 16, 1)


class Chunk:
    def __init__(self, ticker, days, per_day):
        self.ticker, self.days, self.per_day = ticker, days, per_day     # per_day: {day: [contract dict]}
        syms = sorted({c['raw'] for cs in per_day.values() for c in cs})
        self.symbols = syms

    def requests(self, schema):
        start, end = bar_window(self.days)
        for i in range(0, len(self.symbols), MAX_SYMBOLS):
            yield dict(start=start, end=end, symbols=self.symbols[i:i + MAX_SYMBOLS], schema=schema,
                       stype_in='raw_symbol'), i // MAX_SYMBOLS


def raw_path(ticker, schema, days, part):
    return os.path.join(DB_DIR, 'raw', schema, f"{ticker}_{days[0]}_{days[-1]}_{part}.dbn.zst")


def build_chunks(client, tickers, start, end, window, n_exp, spots, chunk, budget, ledger, only_weeks=None):
    """Download (and price) definitions as needed, then build per-ticker chunks. Raises SystemExit if
    the definition downloads alone would exceed the budget."""
    chunks, skipped = [], []
    for tk in tickers:
        days = ticker_days(tk, start, end)
        if not days:
            skipped.append(f"{tk}: no trading days in range (SPCX options start {SPCX_OPTIONS_START})")
            continue
        for wk, wdays in group_weeks(days).items():
            if only_weeks is not None and wk not in only_weeks:
                continue
            dday = pick_def_day(wdays)
            defs = load_definitions(tk, dday)
            if defs is None:
                q = quote(client, **def_request(tk, dday))
                ledger['defs'] += q['cost']
                ledger['n_def'] += 1
                if ledger['defs'] + ledger['bars'] > budget:
                    raise SystemExit(f"REFUSING: definitions alone (${ledger['defs']:.4f}) exceed --max-cost "
                                     f"${budget:.2f}.")
                download_definitions(client, tk, dday)
                defs = load_definitions(tk, dday)
            per_day = {}
            for d in wdays:
                pc = spots.prior_close(tk, d, start, end)
                if pc is None:
                    skipped.append(f"{tk} {d}: no prior close")
                    continue
                sel, _ = select_for_day(defs, d, pc, window, n_exp)
                if sel:
                    per_day[d] = sel
                else:
                    skipped.append(f"{tk} {d}: no contracts (definitions of {dday} have {len(defs)})")
            if not per_day:
                continue
            groups = [sorted(per_day)] if chunk == 'week' else [[d] for d in sorted(per_day)]
            for g in groups:
                chunks.append(Chunk(tk, g, {d: per_day[d] for d in g}))
    return chunks, skipped


def price_chunks(client, chunks, schemas, ledger_name='bars'):
    """metadata.get_cost for every request (concurrently). Returns per-schema totals; annotates chunks."""
    totals = {s: {'cost': 0.0, 'records': 0, 'bytes': 0, 'n': 0, 'by_ticker': {}} for s in schemas}
    jobs = [(ch, s, req) for ch in chunks for s in schemas for req, _p in ch.requests(s)]

    def one(job):
        _ch, _s, req = job
        try:
            return quote(client, **req)
        except Exception as e:  # noqa: BLE001
            return {'cost': 0.0, 'records': 0, 'bytes': 0, 'error': str(e)[:120]}

    results = pmap(one, jobs)
    by = {}
    for (ch, s, _req), q in zip(jobs, results):
        by.setdefault((id(ch), s), []).append(q)
    for ch in chunks:
        ch.quotes = {}
        for s in schemas:
            qs = by.get((id(ch), s), [])
            q = {k: sum(x[k] for x in qs) for k in ('cost', 'records', 'bytes')}
            q['errors'] = [x['error'] for x in qs if x.get('error')]
            ch.quotes[s] = q
            t = totals[s]
            for k in ('cost', 'records', 'bytes'):
                t[k] += q[k]
            t['n'] += 1
            b = t['by_ticker'].setdefault(ch.ticker, {'cost': 0.0, 'records': 0, 'bytes': 0})
            for k in ('cost', 'records', 'bytes'):
                b[k] += q[k]
    return totals


# ---------------------------------------------------------------- pulling and CSV output

def read_raw(path):
    if path.endswith('.pkl'):
        import pandas as pd
        return pd.read_pickle(path)
    import databento as db
    return db.DBNStore.from_file(path).to_df(price_type='float', pretty_ts=True, map_symbols=True)


def _scan_raw_files(ticker, schema, ext):
    d = os.path.join(DB_DIR, 'raw', schema)
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        if not name.startswith(ticker + '_') or not name.endswith('_0' + ext):
            continue
        try:
            a, b = name[len(ticker) + 1:-len('_0' + ext)].split('_')
            out.append((dt.date.fromisoformat(a), dt.date.fromisoformat(b), os.path.join(d, name)))
        except ValueError:
            continue
    return out


def cached_parts(ch, schema, ext):
    """Raw files already on disk (paid for) whose date range covers the chunk's session: exact chunk file
    first, otherwise smaller cached files that tile [first day, last day]. Returns list of paths or None."""
    exact = raw_path(ch.ticker, schema, ch.days, 0).replace('.dbn.zst', ext)
    files = _scan_raw_files(ch.ticker, schema, ext)
    if os.path.exists(exact):
        return [exact]
    first, last = ch.days[0], ch.days[-1]
    inside = sorted((a, b, p) for a, b, p in files if a >= first and b <= last and p != exact)
    # tile the trading days of the chunk (a cached file covers the trading days within its date range)
    covered = set()
    used = []
    for a, b, p in inside:
        days = {d for d in ch.days if a <= d <= b}
        if days - covered:
            used.append(p)
            covered |= days
    return used if covered == set(ch.days) else None


def fetch_raw(client, ch, schema, allow_download=True):
    import pandas as pd
    frames = []
    ext = '.pkl' if getattr(client, 'is_fake', False) else '.dbn.zst'
    cached = cached_parts(ch, schema, ext)
    if cached is not None:
        for p in cached:
            frames.append(read_raw(p))
        return pd.concat(frames) if len(frames) > 1 else frames[0]
    if not allow_download:
        return None
    for req, part in ch.requests(schema):
        path = raw_path(ch.ticker, schema, ch.days, part).replace('.dbn.zst', ext)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.part'
        if os.path.exists(tmp):
            os.remove(tmp)
        retry(lambda: client.timeseries.get_range(dataset=DATASET, stype_out='instrument_id', path=tmp, **req))
        os.replace(tmp, path)          # only a complete download becomes a cache file
        frames.append(read_raw(path))
    return pd.concat(frames) if frames else None


def osi_compact(raw):
    return re.sub(r'\s+', '', raw)


def nz(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def cbbo_rows(df, ch, spots, start, end):
    """Hourly snapshot rows: last cbbo-1m record at or before each snapshot time (same ET day)."""
    import pandas as pd
    if df is None or not len(df):
        return {}
    df = df.reset_index()
    tcol = 'ts_recv' if 'ts_recv' in df.columns else df.columns[0]
    df['_ts'] = pd.to_datetime(df[tcol], utc=True)
    df = df.sort_values('_ts')
    out = {}
    meta = {c['raw']: c for cs in ch.per_day.values() for c in cs}
    for day, contracts in sorted(ch.per_day.items()):
        want = {c['raw'] for c in contracts}
        for hh, mm in SNAP_TIMES:
            t = et_to_utc(day, hh, mm)
            if hh * 60 + mm > 16 * 60 or (day in EARLY_CLOSE and hh >= 13):
                continue
            sub = df[(df['symbol'].isin(want)) & (df['_ts'] <= pd.Timestamp(t)) &
                     (df['_ts'] >= pd.Timestamp(et_to_utc(day, 9, 30)))]
            if not len(sub):
                continue
            last = sub.groupby('symbol').tail(1)
            spot = spots.spot_at(ch.ticker, t, start, end)
            for _, r in last.iterrows():
                c = meta[r['symbol']]
                bid, ask = nz(r.get('bid_px_00')), nz(r.get('ask_px_00'))
                mid = round((bid + ask) / 2, 4) if bid and ask and bid > 0 and ask > 0 else None
                te = r.get('ts_event')
                te = pd.Timestamp(te) if te is not None and not pd.isna(te) and pd.Timestamp(te).year > 2000 else None
                out.setdefault(day, []).append({
                    'snapshot_utc': cc.fmt_utc(t), 'snapshot_et': cc.fmt_et(t), 'ticker': ch.ticker,
                    'spot': spot, 'expiry': c['expiry'].isoformat(), 'right': c['right'], 'strike': c['strike'],
                    'contract_symbol': osi_compact(c['raw']), 'bid': bid, 'ask': ask, 'mid': mid,
                    'last': nz(r.get('price')),
                    'last_trade_utc': cc.fmt_utc(te.to_pydatetime()) if te is not None else None,
                    'last_trade_et': cc.fmt_et(te.to_pydatetime()) if te is not None else None,
                    'volume': None, 'open_interest': None, 'iv': None, 'source': 'databento',
                    'quote_time_utc': cc.fmt_utc(r['_ts'].to_pydatetime()),
                })
    return out


OHLCV_FIELDS = ['bar_start_utc', 'bar_start_et', 'ticker', 'expiry', 'right', 'strike', 'contract_symbol',
                'open', 'high', 'low', 'close', 'volume', 'source']


def ohlcv_rows(df, ch):
    import pandas as pd
    out = {}
    if df is None or not len(df):
        return out
    df = df.reset_index()
    tcol = 'ts_event' if 'ts_event' in df.columns else df.columns[0]
    df['_ts'] = pd.to_datetime(df[tcol], utc=True)
    meta = {c['raw']: c for cs in ch.per_day.values() for c in cs}
    for _, r in df.iterrows():
        c = meta.get(r['symbol'])
        if not c:
            continue
        t = r['_ts'].to_pydatetime()
        day = t.astimezone(ET).date()
        if day not in ch.per_day or c['raw'] not in {x['raw'] for x in ch.per_day[day]}:
            continue
        out.setdefault(day, []).append({
            'bar_start_utc': cc.fmt_utc(t), 'bar_start_et': cc.fmt_et(t), 'ticker': ch.ticker,
            'expiry': c['expiry'].isoformat(), 'right': c['right'], 'strike': c['strike'],
            'contract_symbol': osi_compact(c['raw']), 'open': r['open'], 'high': r['high'], 'low': r['low'],
            'close': r['close'], 'volume': r['volume'], 'source': 'databento'})
    return out


def write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: ('' if r.get(k) is None else r.get(k)) for k in fields})


# ---------------------------------------------------------------- reporting

def fmt_gb(b):
    return f"{b / 1e9:.3f} GB" if b >= 1e8 else f"{b / 1e6:.2f} MB"


def print_totals(title, totals, ledger):
    log(f"\n== {title} ==")
    log(f"  definitions: {ledger['n_def']} requests priced/downloaded, ${ledger['defs']:.4f}")
    grand = ledger['defs']
    for s, t in totals.items():
        log(f"  {s}: {t['n']} chunks, {t['records']:,} records, {fmt_gb(t['bytes'])}, estimated ${t['cost']:.4f}")
        for tk, b in sorted(t['by_ticker'].items()):
            log(f"      {tk:6} {b['records']:>11,} rec {fmt_gb(b['bytes']):>10}  ${b['cost']:.4f}")
        grand += t['cost']
    log(f"  TOTAL estimated: ${grand:.4f}")
    return grand


# ---------------------------------------------------------------- modes

def run_pull(client, a, spots, start, end, tickers):
    schemas = ['cbbo-1m', 'ohlcv-1h'] if a.schema == 'both' else [a.schema]
    ledger = {'defs': 0.0, 'bars': 0.0, 'n_def': 0}
    chunks, skipped = build_chunks(client, tickers, start, end, a.window, a.expirations, spots, a.chunk,
                                   a.max_cost, ledger)
    for s in skipped[:10]:
        log(f"  skipped: {s}")
    if not chunks:
        log("Nothing to pull.")
        return 1
    totals = price_chunks(client, chunks, schemas)
    for s in schemas:
        errs = [e for ch in chunks for e in ch.quotes[s]['errors']]
        if errs:
            log(f"  note: {len(errs)} pricing request(s) failed, e.g. {errs[0]}")
    grand = print_totals(f"estimate for {start}..{end} {','.join(tickers)}", totals, ledger)
    for s in schemas:
        log(f"  list-price sanity check {s}: {fmt_gb(totals[s]['bytes'])} x ${LIST_PRICE_PER_GB[s]}/GB = "
            f"${totals[s]['bytes'] / 1e9 * LIST_PRICE_PER_GB[s]:.4f}")
    if grand > a.max_cost:
        log(f"\nREFUSING to download: estimate ${grand:.4f} > --max-cost ${a.max_cost:.2f}. "
            "Raise --max-cost, shorten the range or pick one schema.")
        return 2
    if a.estimate_only:
        return 0
    # what is already cached (paid for earlier) is not bought again
    ext = '.pkl' if getattr(client, 'is_fake', False) else '.dbn.zst'
    todo = [ch for ch in chunks if any(cached_parts(ch, s_, ext) is None for s_ in schemas)]
    cached_cost = sum(ch.quotes[s_]['cost'] for ch in chunks if ch not in todo for s_ in schemas)
    new_cost = sum(ch.quotes[s_]['cost'] for ch in todo for s_ in schemas)
    log(f"\nCache: {len(chunks) - len(todo)} of {len(chunks)} chunks already downloaded (~${cached_cost:.4f} already paid); "
        f"{len(todo)} to download (~${new_cost:.4f}).")
    if ledger['defs'] + new_cost > a.max_cost:
        log(f"REFUSING to download: remaining cost ${ledger['defs'] + new_cost:.4f} > --max-cost ${a.max_cost:.2f}.")
        return 2
    log(f"Estimate ${grand:.4f} <= --max-cost ${a.max_cost:.2f}; downloading ...")
    summary = {}
    done = 0
    for ch in chunks:
        done += 1
        log(f"  [{done}/{len(chunks)}] {ch.ticker} {ch.days[0]}..{ch.days[-1]}: {len(ch.symbols)} contracts "
            f"({'cached' if ch not in todo else 'download'})")
        if 'cbbo-1m' in schemas:
            df = fetch_raw(client, ch, 'cbbo-1m')
            for day, rows in cbbo_rows(df, ch, spots, start, end).items():
                p = os.path.join(a.out_dir or OUT_CBBO, day.isoformat(), f"{ch.ticker}.csv")
                write_csv(p, cc.CSV_FIELDS, rows)
                summary[(ch.ticker, day, 'cbbo-1m')] = (len(rows), p)
        if 'ohlcv-1h' in schemas:
            df = fetch_raw(client, ch, 'ohlcv-1h')
            for day, rows in ohlcv_rows(df, ch).items():
                p = os.path.join(OUT_OHLCV, day.isoformat(), f"{ch.ticker}.csv")
                write_csv(p, OHLCV_FIELDS, rows)
                summary[(ch.ticker, day, 'ohlcv-1h')] = (len(rows), p)
    log("\nWrote:")
    for (tk, day, s), (n, p) in sorted(summary.items(), key=lambda x: (x[0][0], str(x[0][1]), x[0][2])):
        log(f"  {tk} {day} {s}: {n} rows -> {os.path.relpath(p, PROJECT)} ({os.path.getsize(p):,} bytes)")
    return 0


def sample_weeks(all_weeks, n):
    if n >= len(all_weeks):
        return list(all_weeks)
    step = (len(all_weeks) - 1) / max(1, n - 1)
    return sorted({all_weeks[int(round(i * step))] for i in range(n)})


def run_estimate_full(client, a, spots, start, end, tickers):
    """Price the whole job: sampled weeks scaled to all weeks (definitions and bars); --exact prices every week."""
    schemas = ['cbbo-1m', 'ohlcv-1h']
    log(f"Full-job estimate {start}..{end}, tickers {' '.join(tickers)}, +/-{a.window:.0%} strikes, "
        f"{a.expirations} weekly expiries, schemas {schemas}")
    # 1) definitions: exact cost for every (ticker, week)
    per_tk_weeks = {}
    def_jobs, def_scale = [], {}
    for tk in tickers:
        wk = group_weeks(ticker_days(tk, start, end))
        per_tk_weeks[tk] = wk
        ws = sorted(wk)
        pick = ws if a.exact else sample_weeks(ws, a.sample_weeks)
        for w in pick:
            def_jobs.append((tk, pick_def_day(wk[w])))
        if ws:
            def_scale[tk] = len(ws) / len(pick)
    def price_def(j):
        c = quote_cost(client, **def_request(*j))
        log(f"    priced definitions {j[0]} {j[1]}: ${c:.4f}")
        return c
    def_costs = pmap(price_def, def_jobs)
    def_cost = sum(c * def_scale[j[0]] for j, c in zip(def_jobs, def_costs))
    n_def = sum(len(g) for g in per_tk_weeks.values())
    # 2) bars: sample weeks per ticker
    result = {s: {} for s in schemas}
    ledger = {'defs': 0.0, 'bars': 0.0, 'n_def': 0}
    for tk in tickers:
        weeks = sorted(per_tk_weeks[tk])
        if not weeks:
            continue
        pick = weeks if a.exact else sample_weeks(weeks, a.sample_weeks)
        sub_days = [d for w in pick for d in per_tk_weeks[tk][w]]
        chunks, skipped = build_chunks(client, [tk], min(sub_days), max(sub_days), a.window, a.expirations,
                                       spots, 'week', a.max_cost, ledger, only_weeks=set(pick))
        totals = price_chunks(client, chunks, schemas)
        n_days_total = sum(len(v) for v in per_tk_weeks[tk].values())
        n_days_sampled = sum(len(c.days) for c in chunks)
        scale = n_days_total / max(1, n_days_sampled)
        for s in schemas:
            t = totals[s]
            result[s][tk] = {'cost': t['cost'] * scale, 'records': t['records'] * scale, 'bytes': t['bytes'] * scale,
                             'sampled_days': n_days_sampled, 'days': n_days_total}
        log(f"  {tk}: priced {len(chunks)} sample weeks ({n_days_sampled} of {n_days_total} trading days)")
    log(f"\nFull-job estimate (sampled weeks scaled to all trading days):")
    log(f"  definitions total: ${def_cost:.2f}   (sample definitions actually downloaded: ${ledger['defs']:.4f})")
    grand = def_cost
    for s in schemas:
        tot = sum(v['cost'] for v in result[s].values())
        log(f"  {s}: ~{sum(v['records'] for v in result[s].values()):,.0f} records, "
            f"~{fmt_gb(sum(v['bytes'] for v in result[s].values()))}, ~${tot:,.2f}")
        for tk, v in result[s].items():
            log(f"      {tk:6} ~{v['records']:>13,.0f} rec ~{fmt_gb(v['bytes']):>10}  ~${v['cost']:,.2f}  "
                f"(sampled {v['sampled_days']}/{v['days']} days)")
        grand += tot
    log(f"  TOTAL (defs + both schemas): ~${grand:,.2f};  cbbo-1m + defs only: "
        f"~${def_cost + sum(v['cost'] for v in result['cbbo-1m'].values()):,.2f}")
    log("  Reference: new-user credit $125; Standard plan $199/month includes the last 12 months of L1 "
        "(cbbo-1m) and all L0 history (definitions, ohlcv).")
    return 0


def run_check(client):
    r = client.metadata.get_dataset_range(DATASET)
    log(f"OPRA.PILLAR range: {r['start'][:10]} .. {r['end'][:16]}; "
        f"cbbo-1m from {r['schema']['cbbo-1m']['start'][:10]}, ohlcv-1h from {r['schema']['ohlcv-1h']['start'][:10]}")
    q = quote(client, **def_request('TSLA', dt.date(2026, 12, 4)))
    log(f"TSLA.OPT definitions for 2026-12-04: {q['records']:,} records, {fmt_gb(q['bytes'])}, ${q['cost']:.4f}")
    return 0


# ---------------------------------------------------------------- offline self-test

class _FakeStore:
    def __init__(self, df):
        self.df = df

    def to_df(self, **kw):
        return self.df


class FakeClient:
    """Offline stand-in for databento.Historical: synthetic TSLA-like data, same call shapes."""
    is_fake = True

    def __init__(self):
        self.metadata = self
        self.timeseries = self

    def _symbols(self, days_from=dt.date(2026, 11, 20), weeks=8):
        out = []
        fri = dt.date(2026, 11, 20)
        for w in range(weeks):
            e = fri + dt.timedelta(days=7 * w)
            for k in range(200, 505, 5):
                for rt in 'CP':
                    out.append(f"TSLA  {e:%y%m%d}{rt}{k * 1000:08d}")
        out.append('TSLA1 261218C00380000')          # adjusted root: must be ignored
        return out

    def _sel(self, symbols):
        return list(symbols)

    def get_cost(self, **kw):
        return self.get_billable_size(**kw) / 1e9 * LIST_PRICE_PER_GB.get(kw['schema'], 5.0)

    def get_record_count(self, **kw):
        if kw['schema'] == 'definition':
            return len(self._symbols())
        return len(kw['symbols']) * 60

    def get_billable_size(self, **kw):
        return self.get_record_count(**kw) * (400 if kw['schema'] == 'definition' else 80)

    def get_range(self, dataset, start, end, symbols, schema, stype_in, stype_out, path=None, **kw):
        import pandas as pd
        if schema == 'definition':
            df = pd.DataFrame({'raw_symbol': self._symbols()})
        else:
            rows = []
            s0 = pd.Timestamp(start)
            for sym in symbols:
                p = osi_k(sym)
                t = s0
                while t < pd.Timestamp(end):
                    et = t.tz_convert(ET)
                    if et.weekday() < 5 and 9 * 60 + 30 <= et.hour * 60 + et.minute < 16 * 60 and (t.minute % 7 == 0):
                        bid = max(0.05, round(abs(350 - p) * 0.1 + 1, 2))
                        if schema == 'cbbo-1m':
                            rows.append({'ts_recv': t, 'ts_event': t - pd.Timedelta(seconds=30), 'price': bid + 0.02,
                                         'size': 1, 'bid_px_00': bid, 'ask_px_00': bid + 0.05, 'symbol': sym})
                        else:
                            rows.append({'ts_event': t.floor('h'), 'open': bid, 'high': bid + 1, 'low': bid - 0.01,
                                         'close': bid + 0.02, 'volume': 3, 'symbol': sym})
                    t += pd.Timedelta(minutes=1)
            df = pd.DataFrame(rows)
            if len(df):
                df = df.set_index('ts_recv' if schema == 'cbbo-1m' else 'ts_event', drop=False)
                df.index.name = None
            if schema == 'ohlcv-1h' and len(df):
                df = df.drop_duplicates(['ts_event', 'symbol'])
        if path:
            df.to_pickle(path)
        return _FakeStore(df)


def osi_k(sym):
    return int(sym[-8:]) / 1000.0


class FakeSpots(YahooSpots):
    def prior_close(self, ticker, day, start, end):
        return 352.0

    def spot_at(self, ticker, t_utc, start, end):
        return 353.5


def selftest():
    global DB_DIR, OUT_CBBO, OUT_OHLCV
    import tempfile
    tmp = tempfile.mkdtemp(prefix='dbn_selftest_')
    DB_DIR, OUT_CBBO, OUT_OHLCV = (os.path.join(tmp, x) for x in ('databento', 'cbbo', 'ohlcv'))
    a = argparse.Namespace(schema='both', max_cost=5.0, window=0.20, expirations=2, chunk='week',
                           estimate_only=False, out_dir=None, sample_weeks=2, exact=False)
    fake, spots = FakeClient(), FakeSpots()
    day = dt.date(2026, 12, 4)
    rc = run_pull(fake, a, spots, day, day, ['TSLA'])
    assert rc == 0, rc
    p = os.path.join(OUT_CBBO, '2026-12-04', 'TSLA.csv')
    rows = list(csv.DictReader(open(p)))
    assert list(rows[0].keys()) == cc.CSV_FIELDS, rows[0].keys()
    strikes = {float(r['strike']) for r in rows}
    assert min(strikes) >= 352 * 0.8 and max(strikes) <= 352 * 1.2, (min(strikes), max(strikes))
    assert {r['expiry'] for r in rows} == {'2026-12-04', '2026-12-11'}, {r['expiry'] for r in rows}
    assert {r['right'] for r in rows} == {'C', 'P'}
    assert all('TSLA1' not in r['contract_symbol'] for r in rows)
    times = {r['snapshot_et'][11:16] for r in rows}
    assert times == {f"{h:02d}:{m:02d}" for h, m in SNAP_TIMES}, times
    log(f"selftest rows: {len(rows)}; strikes {min(strikes)}..{max(strikes)}; expiries {sorted({r['expiry'] for r in rows})}")
    # refusal path: a tiny --max-cost must stop the run before any bar download
    shutil_tmp = os.path.join(tmp, 'x')
    DB_DIR = shutil_tmp
    a2 = argparse.Namespace(**{**vars(a), 'max_cost': 0.0001, 'schema': 'ohlcv-1h'})
    try:
        refused = run_pull(fake, a2, spots, day, day, ['TSLA']) == 2
    except SystemExit:
        refused = True
    assert refused, "expected a refusal above --max-cost"
    log("selftest OK (offline; no network, no cost)")
    return 0


# ---------------------------------------------------------------- CLI

def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--tickers', nargs='+', default=None, help="default: the 12 scan tickers")
    p.add_argument('--date', help="single trading day to pull (YYYY-MM-DD); shorthand for --start/--end")
    p.add_argument('--start', help=f"range start (default {FULL_START} for --estimate-only)")
    p.add_argument('--end', help=f"range end inclusive (default {FULL_END} for --estimate-only)")
    p.add_argument('--schema', choices=['cbbo-1m', 'ohlcv-1h', 'both'], default='cbbo-1m')
    p.add_argument('--max-cost', type=float, default=5.0, help="refuse to download above this USD estimate (default 5)")
    p.add_argument('--estimate-only', action='store_true',
                   help="price only; with no --date/--start it prices the full year x 12 tickers x both schemas")
    p.add_argument('--sample-weeks', type=int, default=4, help="weeks sampled per ticker for the full estimate")
    p.add_argument('--exact', action='store_true', help="full estimate on every week (downloads all definitions)")
    p.add_argument('--window', type=float, default=0.20, help="strike window as fraction of prior close")
    p.add_argument('--expirations', type=int, default=2)
    p.add_argument('--chunk', choices=['day', 'week'], default='week')
    p.add_argument('--out-dir', default=None, help="override CSV output folder for cbbo snapshots")
    p.add_argument('--check', action='store_true', help="verify the key and show dataset ranges (free)")
    p.add_argument('--store-key', nargs='?', const='', metavar='FILE',
                   help="store the key from FILE (or $DATABENTO_API_KEY) in the Keychain")
    p.add_argument('--selftest', action='store_true', help="offline test with a fake client")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if a.selftest:
        return selftest()
    if a.store_key is not None:
        store_key(a.store_key or None)
        return 0
    import databento as db
    client = db.Historical(get_api_key())
    if a.check:
        return run_check(client)
    tickers = [t.upper() for t in (a.tickers or cc.DEFAULT_TICKERS)]
    spots = YahooSpots()
    if a.estimate_only and not (a.date or a.start):
        return run_estimate_full(client, a, spots, FULL_START, FULL_END, tickers)
    if a.date:
        start = end = dt.date.fromisoformat(a.date)
    else:
        if not a.start:
            raise SystemExit("give --date or --start/--end (or --estimate-only for the full job)")
        start = dt.date.fromisoformat(a.start)
        end = dt.date.fromisoformat(a.end) if a.end else start
    return run_pull(client, a, spots, start, end, tickers)


if __name__ == '__main__':
    sys.exit(main())
