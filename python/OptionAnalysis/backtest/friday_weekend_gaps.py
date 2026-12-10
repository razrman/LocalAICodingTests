#!/usr/bin/env python3
"""Weekend-gap part of the Friday buyback study: for assigned weeks (call ITM at expiry), the cost of rebuying the 500 shares
at the next session's open versus at the expiry-day close, and the same for Friday buybacks at 15:30 / 15:55."""
import os, sys
from datetime import date
import pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backtest"))
import assignment_account as aa
w = pd.read_csv(os.path.join(ROOT, "reports", "friday", "friday_buyback_weeks.csv"))
opens, closes = aa.load_ohlc(os.path.join(ROOT, "reports", "y2025", "tsla_daily_ohlc.csv"))
o2, c2 = aa.load_ohlc(os.path.join(ROOT, "reports", "tsla_daily_ohlc.csv"))
opens.update(o2); closes.update(c2)
days = sorted(closes)
base = w[(w.method == "A") & (w.fill == "bid")].copy()
base["expiry"] = pd.to_datetime(base.expiry).dt.date
rows = []
for r in base.itertuples():
    if not r.itm:
        continue
    nxt = min(d for d in days if d > r.expiry)
    rows.append(dict(sale=r.sale, level=r.level, sale_day=r.sale_day, expiry=r.expiry, strike=r.strike, close=closes[r.expiry],
                     next_day=nxt, next_open=opens[nxt], gap_pct=opens[nxt] / closes[r.expiry] - 1,
                     rebuy_open_minus_close=(opens[nxt] - closes[r.expiry]) * 500,
                     holiday_expiry=r.expiry.weekday() != 4))
g = pd.DataFrame(rows).drop_duplicates(["sale", "level", "expiry"])
g.to_csv(os.path.join(ROOT, "reports", "friday", "weekend_gaps.csv"), index=False)
for (s, l), x in g.groupby(["sale", "level"]):
    for yn, a, b in (("2025", "2024-12-10", "2025-12-09"), ("2026", "2025-12-10", "2026-12-09")):
        y = x[(x.sale_day >= a) & (x.sale_day <= b)]
        print("%s %d%% %s: assigned weeks %d, rebuy at next open minus rebuy at close: total %+8.0f, open lower in %d, open higher in %d" % (
            s, l, yn, len(y), y.rebuy_open_minus_close.sum(), (y.rebuy_open_minus_close < 0).sum(), (y.rebuy_open_minus_close > 0).sum()))
        print(y.sort_values("rebuy_open_minus_close")[["expiry", "close", "next_day", "next_open", "gap_pct", "rebuy_open_minus_close"]].iloc[[0, -1]].to_string())
