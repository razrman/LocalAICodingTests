#!/usr/bin/env python3
"""John's variant: sell 5 contracts at 105% OTM at 10:00 ET every Thursday (and, as a variant, every Wednesday) for the
NEXT week's expiry, and let the previous call expire. No stops, no rolls. Overlap: 10 contracts for one day (Thu -> Fri)
or three days (Wed -> Fri).

Quotes: last cbbo-1m record at or before 10:00 ET from the cached raw Databento files (data/databento/raw/cbbo-1m),
extracted once into reports/cbbo_10et/quotes_1000et.csv (no download). Spot at 10:00: Yahoo 1-hour bars interpolated,
the same method the snapshot CSVs use (reports/cbbo_10et/yahoo_hourly_spots.csv).
Expiry: bought back at the expiry day's 15:55 ask if ITM (shares kept), else expires worthless; intrinsic at the official
close is also computed. Open trades at the end of the data are marked at the last 15:55 ask.
Commissions/fees: same model as strategy_backtest.py.

  python3 backtest/thursday_1000_hold.py
"""
import argparse, csv, glob, json, os, statistics, sys
from collections import OrderedDict
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402

QTY = 5
SHARES = 1000          # John: 1,000 TSLA shares
OTM = 1.05


def exp_date(s):
    return datetime.strptime("20" + str(s), "%Y%m%d").date()


def build_cache(root):
    """Extract last cbbo-1m record at/before 10:00, 09:45, 10:30, 15:55 ET per contract per day from the raw files."""
    import databento as db
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    out = []
    for f in sorted(glob.glob(os.path.join(root, "data", "databento", "raw", "cbbo-1m", "TSLA_*.dbn.zst"))):
        df = db.DBNStore.from_file(f).to_df(price_type="float", pretty_ts=True, map_symbols=True).reset_index()
        df["ts"] = pd.to_datetime(df["ts_recv"], utc=True)
        df["sym"] = df.symbol.str.replace(" ", "")
        df["expiry"] = df.sym.str[4:10]
        df["right"] = df.sym.str[10]
        df["strike"] = df.sym.str[11:].astype(int) / 1000
        df["day"] = df.ts.dt.tz_convert(et).dt.date
        for d, g in df.groupby("day"):
            g = g.sort_values("ts")
            for hh, mm in ((10, 0), (9, 45), (10, 30), (15, 55)):
                t = pd.Timestamp(datetime(d.year, d.month, d.day, hh, mm, tzinfo=et)).tz_convert("UTC")
                last = g[g.ts <= t].groupby("sym").tail(1).copy()
                last["target"] = t
                last["hhmm"] = "%02d:%02d" % (hh, mm)
                out.append(last[["day", "hhmm", "target", "ts", "sym", "expiry", "right", "strike", "bid_px_00", "ask_px_00"]])
    r = pd.concat(out)
    path = os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    r.to_csv(path, index=False)
    return path


class Quotes:
    def __init__(self, path):
        q = pd.read_csv(path, dtype={"expiry": str})
        q["day"] = pd.to_datetime(q.day).dt.date
        self.q = {}
        for (d, h), g in q.groupby(["day", "hhmm"]):
            self.q[(d, h)] = {(exp_date(e), r, float(k)): (b, a) for e, r, k, b, a in
                              zip(g.expiry, g.right, g.strike, g.bid_px_00, g.ask_px_00)}
        self.days = sorted({d for d, h in self.q})

    def get(self, d, h, exp, k):
        v = self.q.get((d, h), {}).get((exp, "C", float(k)))
        if v is None:
            return None
        b, a = v
        if pd.isna(b) or pd.isna(a):
            return None
        return float(b), float(a)

    def expiries(self, d, h):
        return sorted({e for (e, r, k) in self.q.get((d, h), {})})

    def strikes(self, d, h, exp):
        return sorted({k for (e, r, k) in self.q.get((d, h), {}) if e == exp and r == "C"})


def load_spots(path):
    s = {}
    for r in csv.DictReader(open(path)):
        s[(date.fromisoformat(r["day"]), r["hhmm"])] = float(r["yspot"])
    return s


def load_close(path):
    return {date.fromisoformat(r["date"]): float(r["close"]) for r in csv.DictReader(open(path))}


def sale_days(days, wd):
    """One sale day per week: the weekday wd (2=Wed, 3=Thu); if it is a holiday, the previous trading day."""
    weeks = OrderedDict()
    for d in days:
        weeks.setdefault(sb.monday(d), []).append(d)
    out = []
    for mon, ds in weeks.items():
        cand = [d for d in ds if d.weekday() == wd]
        if not cand and max(ds) >= mon + timedelta(days=wd):
            cand = [d for d in ds if d.weekday() < wd]      # the weekday is a holiday; an unfinished last week is skipped
        if cand:
            out.append(max(cand))
    return out


def run(Q, spots, close, wd, fill):
    trades = []
    for d in sale_days(Q.days, wd):
        spot = spots.get((d, "10:00"))
        if spot is None:
            continue
        mon = sb.monday(d)
        exps = [e for e in Q.expiries(d, "10:00") if sb.monday(e) == mon + timedelta(days=7)]
        if not exps:
            continue
        exp = exps[0]
        pick = None
        for k in Q.strikes(d, "10:00", exp):
            if k >= OTM * spot:
                qq = Q.get(d, "10:00", exp, k)
                if qq and sb.good_quote(*qq):
                    pick = (k, qq[0], qq[1])
                    break
        if not pick:
            continue
        k, b, a = pick
        px = b if fill == "bid" else round((a + b) / 2, 4)
        t = dict(sale_day=d, week=mon, expiry=exp, strike=k, spot=spot, bid=b, ask=a, fill=px, premium=sb.sell_net(px, QTY),
                 exit_px=None, cost=0.0, net=None, status="open", close_exp=None, intrinsic=0.0, otm=k / spot - 1)
        if exp in close and exp <= Q.days[-1]:
            ce = close[exp]
            t["close_exp"] = ce
            t["intrinsic"] = max(ce - k, 0.0)
            if ce > k:
                qq = Q.get(exp, "15:55", exp, k)
                ask = qq[1] if qq and qq[1] > 0 else t["intrinsic"]
                t.update(exit_px=ask, cost=sb.buy_cost(ask, QTY), status="ITM")
            else:
                t.update(exit_px=0.0, cost=0.0, status="expired")
            t["net"] = t["premium"] - t["cost"]
            t["net_intrinsic"] = t["premium"] - (t["intrinsic"] * QTY * 100 if t["intrinsic"] > 0 else 0.0)
        else:
            last = Q.days[-1]
            qq = Q.get(last, "15:55", exp, k)
            ask = qq[1] if qq and qq[1] > 0 else 0.0
            t.update(exit_px=ask, cost=sb.buy_cost(ask, QTY) if ask > 0 else 0.0, status="open-mtm")
            t["net"] = t["premium"] - t["cost"]
            t["net_intrinsic"] = t["net"]
        t["itm_by_ask"] = t["exit_px"] is not None and t["exit_px"] > 0 and t["status"] in ("ITM", "expired")
        trades.append(t)
    return trades


def stats(trades, w0, w1, spots_avg):
    ts = [t for t in trades if w0 <= t["sale_day"] <= w1]
    nets = [t["net"] for t in ts]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    # drawdown on cumulative by expiry date (when result is realized); open marked at end
    seq = sorted(ts, key=lambda t: (t["expiry"], t["sale_day"]))
    cum, peak, mdd, mdd_at = 0.0, 0.0, 0.0, None
    for t in seq:
        cum += t["net"]
        peak = max(peak, cum)
        if peak - cum > mdd:
            mdd, mdd_at = peak - cum, t["expiry"]
    cap = SHARES * spots_avg
    return dict(trades=len(ts), net=sum(nets), wins=len(wins), losses=len(losses), win_rate=len(wins) / len(ts) if ts else 0,
                avg_win=statistics.mean(wins) if wins else 0.0, avg_loss=statistics.mean(losses) if losses else 0.0,
                itm=sum(1 for t in ts if t["status"] == "ITM"), open=sum(1 for t in ts if t["status"] == "open-mtm"),
                net_intrinsic=sum(t["net_intrinsic"] for t in ts), max_dd=mdd, max_dd_at=mdd_at,
                capital=cap, ret_on_shares=sum(nets) / cap, worst=min(nets) if nets else 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(HERE))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    root = a.root
    out = a.out or os.path.join(root, "reports")
    qpath = os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv")
    if not os.path.exists(qpath):
        build_cache(root)
    Q = Quotes(qpath)
    spots = load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    close = load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    cyc = sb.actual_cycles(sb.load_actual(os.path.join(root, "history", "trades_2026.tsv")))
    first_act = min(sb.monday(c["sale_date"]) for c in cyc)
    last_act = max(sb.monday(c["sale_date"]) for c in cyc)
    A = (date(2026, 1, 7), date(2026, 10, 23))      # trades sold in Jan 7 .. Oct 23
    C = (Q.days[0], Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C)])

    def avg_spot(w0, w1):
        v = [c for d, c in close.items() if w0 <= d <= w1]
        return statistics.mean(v)

    runs = OrderedDict()
    for wd, dname in ((3, "Thursday"), (2, "Wednesday")):
        for fill in ("bid", "mid"):
            runs["%s 10:00 %s" % (dname, fill)] = run(Q, spots, close, wd, fill)

    res = OrderedDict()
    for name, tr in runs.items():
        res[name] = {wn: stats(tr, w0, w1, avg_spot(w0, w1)) for wn, (w0, w1) in windows.items()}
    # actual: group by sale week? use cycles assigned by sale date
    act = {}
    for wn, (w0, w1) in windows.items():
        cs = [c for c in cyc if w0 <= c["sale_date"] <= w1]
        nets = [c["net"] for c in cs]
        wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
        seq = sorted(cs, key=lambda c: (c["close_date"] or c["exp"], c["sale_date"]))
        cum, peak, mdd = 0.0, 0.0, 0.0
        for c in seq:
            cum += c["net"]; peak = max(peak, cum); mdd = max(mdd, peak - cum)
        cap = SHARES * avg_spot(w0, w1)
        act[wn] = dict(trades=len(cs), net=sum(nets), wins=len(wins), losses=len(losses), win_rate=len(wins) / len(cs),
                       avg_win=statistics.mean(wins), avg_loss=statistics.mean(losses) if losses else 0.0, max_dd=mdd,
                       capital=cap, ret_on_shares=sum(nets) / cap)

    # worst 5 weeks per run (by net), with TSLA move sale -> expiry
    worst = {}
    for name, tr in runs.items():
        ws = sorted(tr, key=lambda t: t["net"])[:5]
        worst[name] = [dict(sale=t["sale_day"], expiry=t["expiry"], strike=t["strike"], spot=t["spot"], fill=t["fill"], net=t["net"],
                            close_exp=t["close_exp"], move=(t["close_exp"] / t["spot"] - 1) if t["close_exp"] else None,
                            itm_pct=(t["close_exp"] / t["strike"] - 1) if t["close_exp"] else None) for t in ws]

    # weekly cumulative for chart: by sale week
    weeks = sorted({sb.monday(d) for d in Q.days})
    cumrows = []
    cum = {n: 0.0 for n in runs}
    ca = 0.0
    for w in weeks:
        row = {"week": w}
        ca += sum(c["net"] for c in cyc if sb.monday(c["sale_date"]) == w)
        row["actual"] = ca
        for n, tr in runs.items():
            cum[n] += sum(t["net"] for t in tr if t["week"] == w)
            row[n] = cum[n]
        cumrows.append(row)

    # trade-level csv
    rows = []
    for n, tr in runs.items():
        for t in tr:
            rows.append(dict(variant=n, **{k: v for k, v in t.items()}))
    pd.DataFrame(rows).to_csv(os.path.join(out, "thu1000_trades.csv"), index=False)
    pd.DataFrame(cumrows).to_csv(os.path.join(out, "thu1000_cumulative.csv"), index=False)
    summ = dict(windows={k: [sb.d2s(v[0]), sb.d2s(v[1])] for k, v in windows.items()}, runs=res, actual=act, worst=worst,
                avg_spot={wn: avg_spot(w0, w1) for wn, (w0, w1) in windows.items()})
    json.dump(summ, open(os.path.join(out, "thu1000_summary.json"), "w"), indent=1, default=str)

    L = ["# Thursday / Wednesday 10:00 ET, hold to expiry (generated by backtest/thursday_1000_hold.py)\n",
         "Windows: A = sales Jan 7 to Oct 23 2026, C = sales Dec 10 2025 to Dec 9 2026. 5 contracts. Expiry settled by buyback at the expiry-day 15:55 ask when ITM.\n",
         "| Variant | Window | Net | Trades | Win rate | Avg win | Avg loss | ITM | Open | Max DD | Return on 1,000 shares | Intrinsic-settled net |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n in res:
        for wn in windows:
            s_ = res[n][wn]
            L.append("| %s | %s | %.0f | %d | %.0f%% | %.0f | %.0f | %d | %d | %.0f | %.2f%% | %.0f |" % (
                n, wn, s_["net"], s_["trades"], 100 * s_["win_rate"], s_["avg_win"], s_["avg_loss"], s_["itm"], s_["open"], s_["max_dd"],
                100 * s_["ret_on_shares"], s_["net_intrinsic"]))
    for wn in windows:
        s_ = act[wn]
        L.append("| Actual | %s | %.0f | %d | %.0f%% | %.0f | %.0f | | | %.0f | %.2f%% | |" % (
            wn, s_["net"], s_["trades"], 100 * s_["win_rate"], s_["avg_win"], s_["avg_loss"], s_["max_dd"], 100 * s_["ret_on_shares"]))
    L += ["", "## 5 worst weeks\n", "| Variant | Sale | Expiry | Strike | Spot at sale | Fill | Net | Expiry close | TSLA move |", "|---|---|---|---|---|---|---|---|---|"]
    for n, ws in worst.items():
        for w in ws:
            L.append("| %s | %s | %s | %g | %.2f | %.2f | %.0f | %s | %s |" % (n, w["sale"], w["expiry"], w["strike"], w["spot"], w["fill"], w["net"],
                     w["close_exp"] and "%.2f" % w["close_exp"], w["move"] is not None and "%+.1f%%" % (100 * w["move"])))
    open(os.path.join(out, "thu1000_summary.md"), "w").write("\n".join(L) + "\n")
    for n in res:
        print(n)
        for wn in windows:
            s = res[n][wn]
            print("   %s: net %9.0f (%d trades) win %.0f%% avgW %6.0f avgL %7.0f ITM %d open %d maxDD %7.0f (%s) capital %9.0f ret %.2f%% intrinsic-settle %9.0f" % (
                wn, s["net"], s["trades"], 100 * s["win_rate"], s["avg_win"], s["avg_loss"], s["itm"], s["open"], s["max_dd"], s["max_dd_at"],
                s["capital"], 100 * s["ret_on_shares"], s["net_intrinsic"]))
    print("ACTUAL")
    for wn in windows:
        s = act[wn]
        print("   %s: net %9.0f (%d) win %.0f%% avgW %6.0f avgL %7.0f maxDD %7.0f capital %9.0f ret %.2f%%" % (
            wn, s["net"], s["trades"], 100 * s["win_rate"], s["avg_win"], s["avg_loss"], s["max_dd"], s["capital"], 100 * s["ret_on_shares"]))
    for n, ws in worst.items():
        print("WORST", n)
        for w in ws:
            print("   sale %s exp %s K %g spot %.2f fill %.2f net %8.0f close %s move %s" % (
                w["sale"], w["expiry"], w["strike"], w["spot"], w["fill"], w["net"], w["close_exp"] and round(w["close_exp"], 2),
                w["move"] is not None and "%+.1f%%" % (100 * w["move"])))


if __name__ == "__main__":
    main()
