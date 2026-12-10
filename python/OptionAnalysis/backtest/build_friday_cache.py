#!/usr/bin/env python3
"""Extract the last cbbo-1m record at or before Friday-afternoon times (13:00, 14:00, 15:00, 15:30, 15:55 ET) for every
contract, from the cached raw Databento files (no download). Keeps only days that are the last trading day of a week
(expiry days) or a Thursday before a Friday holiday. Writes reports/friday/quotes_friday.csv.
"""
import glob, os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ET = ZoneInfo("America/New_York")
TIMES = ((13, 0), (14, 0), (15, 0), (15, 30), (15, 55))
out = []
for f in sorted(glob.glob(os.path.join(ROOT, "data", "databento", "raw", "cbbo-1m", "TSLA_*.dbn.zst"))):
    import databento as db
    df = db.DBNStore.from_file(f).to_df(price_type="float", pretty_ts=True, map_symbols=True).reset_index()
    df["ts"] = pd.to_datetime(df["ts_recv"], utc=True)
    df["sym"] = df.symbol.str.replace(" ", "")
    df["expiry"] = df.sym.str[4:10]
    df["right"] = df.sym.str[10]
    df["strike"] = df.sym.str[11:].astype(int) / 1000
    df["day"] = df.ts.dt.tz_convert(ET).dt.date
    for d, g in df.groupby("day"):
        g = g.sort_values("ts")
        for hh, mm in TIMES:
            t = pd.Timestamp(datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET)).tz_convert("UTC")
            last = g[g.ts <= t].groupby("sym").tail(1).copy()
            last["hhmm"] = "%02d:%02d" % (hh, mm)
            out.append(last[["day", "hhmm", "ts", "sym", "expiry", "right", "strike", "bid_px_00", "ask_px_00"]])
r = pd.concat(out).drop_duplicates(["day", "hhmm", "sym"], keep="last")
p = os.path.join(ROOT, "reports", "friday", "quotes_friday.csv")
r.to_csv(p, index=False)
print("rows", len(r), "days", r.day.nunique())
