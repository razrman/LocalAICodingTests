#!/usr/bin/env python3
"""Historical momentum / fear-&-greed score from option_analysis.py, as of each sale moment (10:00 ET), no lookahead.

Reuses the component formulas and weights of option_analysis.momentum_score:
  rsi14 (0.15), price vs SMA20/50/200 (0.10/0.10/0.05), 5- and 20-day return (0.10/0.10), MACD histogram (0.10),
  distance from 52-week high (0.10), ATM IV vs 20-day realized vol (0.10), put/call volume (0.05), put/call OI (0.05).
The cached data has no historical option volume or open interest, so the two put/call components are dropped and the
remaining weights are renormalized (as option_analysis does when a component is missing). ATM IV is computed from the
cached cbbo-1m quotes at 10:00 ET (ATM call and put mids, next 2 weekly expirations, Black-Scholes bisection, r=0.04),
mirroring atm_iv_and_pc.
Price history: Yahoo daily OHLC (2 years, free chart API, saved to reports/fg/yahoo_tsla_daily_2y.json) for completed days
before the sale day; the sale day's "last" price is the 10:00 ET spot (reports/cbbo_10et/yahoo_hourly_spots.csv), the
same spot the strike selection uses. The sale day's daily high is not known at 10:00, so the 52-week high uses prior
days' highs plus the 10:00 spot.
"""
import json, math, os, sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import option_analysis as oa  # noqa: E402
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402

ET = ZoneInfo("America/New_York")


def yahoo_daily(path):
    d = json.load(open(path))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    rows = []
    for t, o, h, l, c in zip(d["timestamp"], q["open"], q["high"], q["low"], q["close"]):
        if c is None:
            continue
        rows.append(dict(date=datetime.fromtimestamp(t, timezone.utc).astimezone(ET).date(), open=o, high=h if h is not None else c, close=c))
    return pd.DataFrame(rows).drop_duplicates("date").sort_values("date").reset_index(drop=True)


def parity_spot(Q, d, h, expiry):
    """Median of C - P + K over the 3 strikes nearest the money for one expiry (same method as the breakeven study)."""
    book = Q.q.get((d, h), {})
    ks = sorted({k for (e, r, k) in book if e == expiry})
    vals = []
    for k in ks:
        c = book.get((expiry, "C", k)); p = book.get((expiry, "P", k))
        if c and p and not any(pd.isna(x) for x in c + p) and c[0] > 0 and p[0] > 0:
            vals.append((k, (c[0] + c[1]) / 2 - (p[0] + p[1]) / 2 + k))
    if not vals:
        return None
    # iterate: pick strikes nearest the parity-implied spot
    s = sorted(v[1] for v in vals)[len(vals) // 2]
    near = sorted(vals, key=lambda v: abs(v[0] - s))[:3]
    return sorted(v[1] for v in near)[len(near) // 2]


def atm_iv(Q, d, h="10:00"):
    """ATM IV: average of ATM call and put mid-implied vols over the next 2 weekly expirations (expiry >= sale day)."""
    book = Q.q.get((d, h), {})
    exps = sorted({e for (e, r, k) in book if e >= d})
    weekly = []
    for e in exps:
        if not weekly or sb.monday(e) != sb.monday(weekly[-1]):
            weekly.append(e)
    weekly = weekly[:2]
    ivs = []
    now = datetime(d.year, d.month, d.day, 10, 0, tzinfo=ET)
    for e in weekly:
        s = parity_spot(Q, d, h, e)
        if s is None:
            continue
        T = (datetime(e.year, e.month, e.day, 16, 0, tzinfo=ET) - now).total_seconds() / (365.0 * 86400)
        if T <= 0:
            continue
        for right in ("C", "P"):
            ks = sorted(k for (ee, r, k) in book if ee == e and r == right)
            if not ks:
                continue
            k = min(ks, key=lambda x: abs(x - s))
            b, a = book[(e, right, k)]
            if pd.isna(b) or pd.isna(a) or b <= 0 or a <= 0:
                continue
            m = (a + b) / 2
            if right == "P":
                m = m + s - k * math.exp(-0.04 * T)     # put via put-call parity -> call-equivalent
            iv = oa.implied_vol(m, s, k, T, 0.04)
            if iv:
                ivs.append(iv)
    return (sum(ivs) / len(ivs) if ivs else None), weekly


def fg_score(daily, d, spot, iv):
    """Score as of sale day d at 10:00 ET. daily: Yahoo daily rows; only dates < d are used, plus spot as today's price."""
    prior = daily[daily.date < d]
    closes = list(prior.close) + [spot]
    highs = list(prior.high)
    W = oa.MOMENTUM_WEIGHTS
    comps = []
    r = oa.rsi(closes)
    if r is not None:
        comps.append(("rsi14", oa.clamp(r), r))
    for n, key in ((20, "sma20"), (50, "sma50"), (200, "sma200")):
        m = oa.sma(closes, n)
        if m:
            pct = (spot / m - 1) * 100
            band = {20: 6, 50: 10, 200: 20}[n]
            comps.append((key, oa.scale(pct, -band, band), pct))
    for n, key, band in ((5, "ret5", 6), (20, "ret20", 12)):
        if len(closes) > n:
            pct = (spot / closes[-1 - n] - 1) * 100
            comps.append((key, oa.scale(pct, -band, band), pct))
    h, slope = oa.macd_hist(closes)
    if h is not None:
        base = 70 if h > 0 else 30
        base += 15 if slope > 0 else -15
        comps.append(("macd", oa.clamp(base), h))
    # 52-week high: prior 251 trading days' highs + today's spot (Yahoo range=1y)
    hi = max(highs[-251:] + [spot])
    dd = (spot / hi - 1) * 100
    comps.append(("high52", oa.scale(dd, -30, 0), dd))
    rv = oa.realized_vol(closes)
    if iv and rv:
        prem = (iv / rv - 1) * 100
        comps.append(("iv_premium", oa.scale(prem, 60, -30), prem))
    wsum = sum(W[k] for k, *_ in comps)
    score = sum(W[k] * sc for k, sc, _ in comps) / wsum
    return score, {k: (sc, raw) for k, sc, raw in comps}, len(prior)


def build(Q=None, daily_path=None, spots_path=None):
    daily = yahoo_daily(daily_path or os.path.join(ROOT, "reports", "fg", "yahoo_tsla_daily_2y.json"))
    if Q is None:
        Q = th.Quotes(os.path.join(ROOT, "reports", "cbbo_10et", "quotes_1000et.csv"))
    spots = th.load_spots(spots_path or os.path.join(ROOT, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    rows = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        for d in th.sale_days(Q.days, wd):
            spot = spots.get((d, "10:00"))
            if spot is None:
                continue
            iv, wk = atm_iv(Q, d)
            score, comps, nprior = fg_score(daily, d, spot, iv)
            # price-only score (no IV) for sensitivity
            score_px, _, _ = fg_score(daily, d, spot, None)
            row = dict(sale_day_name=dname, sale_day=d, spot=spot, iv=iv, fg=score, fg_price_only=score_px, prior_days=nprior,
                       expiries_used=";".join(map(str, wk)))
            for k, (sc, raw) in comps.items():
                row["c_" + k] = sc
                row["raw_" + k] = raw
            rows.append(row)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    df = build()
    df.to_csv(os.path.join(ROOT, "reports", "fg", "fg_sale_days.csv"), index=False)
    pd.set_option("display.width", 250)
    print(df[["sale_day_name", "sale_day", "spot", "iv", "fg", "fg_price_only", "prior_days"]].to_string(index=False))
