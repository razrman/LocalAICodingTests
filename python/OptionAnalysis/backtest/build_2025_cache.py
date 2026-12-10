#!/usr/bin/env python3
"""Build the 10:00 ET quote cache, 10:00 spot cache and daily OHLC for the prior year (Dec 10 2024 - Dec 9 2025) from the
newly purchased Databento cbbo-1m raw files and free Yahoo data. Same extraction as thursday_1000_hold.build_cache
(last cbbo-1m record at or before 10:00 / 09:45 / 10:30 / 15:55 ET per contract per day) and the same Yahoo 1-hour
interpolation for the spot. Writes to reports/y2025/ so the option-year caches are untouched.
"""
import csv, glob, json, os, sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ET = ZoneInfo("America/New_York")
OUT = os.path.join(ROOT, "reports", "y2025")
Y0, Y1 = date(2024, 12, 10), date(2025, 12, 9)


def quotes():
    import databento as db
    out = []
    for f in sorted(glob.glob(os.path.join(ROOT, "data", "databento", "raw", "cbbo-1m", "TSLA_*.dbn.zst"))):
        name = os.path.basename(f)
        start = date.fromisoformat(name.split("_")[1])
        if not (Y0 <= start <= Y1):
            continue
        df = db.DBNStore.from_file(f).to_df(price_type="float", pretty_ts=True, map_symbols=True).reset_index()
        df["ts"] = pd.to_datetime(df["ts_recv"], utc=True)
        df["sym"] = df.symbol.str.replace(" ", "")
        df["expiry"] = df.sym.str[4:10]
        df["right"] = df.sym.str[10]
        df["strike"] = df.sym.str[11:].astype(int) / 1000
        df["day"] = df.ts.dt.tz_convert(ET).dt.date
        for d, g in df.groupby("day"):
            g = g.sort_values("ts")
            for hh, mm in ((10, 0), (9, 45), (10, 30), (15, 55)):
                t = pd.Timestamp(datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET)).tz_convert("UTC")
                last = g[g.ts <= t].groupby("sym").tail(1).copy()
                last["target"] = t
                last["hhmm"] = "%02d:%02d" % (hh, mm)
                out.append(last[["day", "hhmm", "target", "ts", "sym", "expiry", "right", "strike", "bid_px_00", "ask_px_00"]])
    r = pd.concat(out)
    p = os.path.join(OUT, "quotes_1000et.csv")
    r.to_csv(p, index=False)
    return p, r


def hourly_bars():
    r = json.load(open(os.path.join(ROOT, "reports", "fg", "yahoo_tsla_hourly_2y.json")))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    bars = []
    for t, o, c in zip(r["timestamp"], q["open"], q["close"]):
        if o is None or c is None:
            continue
        s = datetime.fromtimestamp(t, timezone.utc)
        se = s.astimezone(ET)
        length = 30.0 if (se.hour == 15 and se.minute == 30) else 60.0
        bars.append((s, o, c, length))
    return bars


def spot_at(bars, day, hh, mm):
    t = datetime(day.year, day.month, day.day, hh, mm, tzinfo=ET).astimezone(timezone.utc)
    for s, o, c, length in bars:
        if s <= t < s + timedelta(minutes=length):
            f = min(1.0, (t - s).total_seconds() / 60 / length)
            return round(o + (c - o) * f, 4)
    return None


def main():
    os.makedirs(OUT, exist_ok=True)
    p, r = quotes()
    days = sorted(set(r.day))
    print("quotes:", p, "rows", len(r), "days", len(days), days[0], days[-1])
    bars = hourly_bars()
    rows = []
    for d in days:
        for hhmm in ("09:45", "10:00", "10:30", "15:55"):
            hh, mm = map(int, hhmm.split(":"))
            rows.append(dict(day=d, hhmm=hhmm, yspot=spot_at(bars, d, hh, mm)))
    sp = pd.DataFrame(rows)
    sp.to_csv(os.path.join(OUT, "yahoo_hourly_spots.csv"), index=False)
    print("spots missing:", int(sp.yspot.isna().sum()))
    sys.path.insert(0, HERE)
    import fg_indicator as fg
    dd = fg.yahoo_daily(os.path.join(ROOT, "reports", "fg", "yahoo_tsla_daily_long.json"))
    dd = dd[(dd.date >= date(2024, 11, 1)) & (dd.date <= date(2025, 12, 31))]
    dd[["date", "close"]].to_csv(os.path.join(OUT, "tsla_daily_close.csv"), index=False)
    dd[["date", "open", "close"]].to_csv(os.path.join(OUT, "tsla_daily_ohlc.csv"), index=False)
    # coverage
    q10 = r[r.hhmm == "10:00"]
    two = ((q10.bid_px_00 > 0) & (q10.ask_px_00 > 0)).mean()
    print("10:00 snapshot: contracts %d, two-sided %.1f%%" % (q10.sym.nunique(), 100 * two))


if __name__ == "__main__":
    main()
