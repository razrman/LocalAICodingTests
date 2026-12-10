#!/usr/bin/env python3
"""Strike-distance sweep on the plain 10:00 ET hold-to-expiry rule (no stops, no buybacks; 5 contracts, 1,000 shares).

John: "How about trying 104%". Strike = first listed strike at or above X% of spot at 10:00 ET that passes the quote
quality check, sold Wednesday or Thursday for the NEXT week's expiry, held to expiry. X in 103, 104, 105, 106, 107, 108, 110.
Same engine as thursday_1000_hold.py (run) and assignment_account.py (account vs buy-and-hold, Monday-open rebuy).
Cached data only (reports/cbbo_10et/quotes_1000et.csv); no downloads.

  python3 backtest/strike_distance_sweep.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import assignment_account as aa  # noqa: E402

LEVELS = [1.03, 1.04, 1.05, 1.06, 1.07, 1.08, 1.10]


def run_otm(Q, spots, close, wd, fill, otm):
    old = th.OTM
    th.OTM = otm
    try:
        return th.run(Q, spots, close, wd, fill)
    finally:
        th.OTM = old


def coverage(Q, spots, wd, otm):
    """Sale days where the cached chain has no listed strike at/above the target, or no such strike with a good quote."""
    notes = []
    for d in th.sale_days(Q.days, wd):
        spot = spots.get((d, "10:00"))
        if spot is None:
            notes.append((str(d), "no spot")); continue
        mon = sb.monday(d)
        exps = [e for e in Q.expiries(d, "10:00") if sb.monday(e) == mon + timedelta(days=7)]
        if not exps:
            notes.append((str(d), "no next-week expiry")); continue
        ks = Q.strikes(d, "10:00", exps[0])
        above = [k for k in ks if k >= otm * spot]
        good = [k for k in above if Q.get(d, "10:00", exps[0], k) and sb.good_quote(*Q.get(d, "10:00", exps[0], k))]
        if not above:
            notes.append((str(d), "no listed strike >= %.0f%%" % (100 * otm)))
        elif not good:
            notes.append((str(d), "no good quote at/above %.0f%%" % (100 * otm)))
    return notes


def ratio(s):
    return abs(s["avg_loss"]) / s["avg_win"] if s["avg_win"] else None


def main():
    root = os.path.dirname(HERE)
    out = os.path.join(root, "reports")
    Q = th.Quotes(os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv"))
    spots = th.load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    close = th.load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    opens, closes = aa.load_ohlc(os.path.join(root, "reports", "tsla_daily_ohlc.csv"))
    A = (date(2026, 1, 7), date(2026, 10, 23))
    C = (Q.days[0], Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C)])
    avg_spot = {wn: sum(c for d, c in close.items() if w0 <= d <= w1) / len([c for d, c in close.items() if w0 <= d <= w1])
                for wn, (w0, w1) in windows.items()}
    res = OrderedDict()
    worst = {}
    trades_all = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        for fill in ("bid", "mid"):
            for otm in LEVELS:
                name = "%s %d%% %s" % (dname, round(100 * otm), fill)
                tr = run_otm(Q, spots, close, wd, fill, otm)
                r = {wn: th.stats(tr, w0, w1, avg_spot[wn]) for wn, (w0, w1) in windows.items()}
                for wn in windows:
                    r[wn]["loss_win_ratio"] = ratio(r[wn])
                rows, na = aa.account_series(tr, Q, opens, closes, "next_open", Q.days[0])
                r["account"] = {wn: aa.window_result(rows, w0, w1) for wn, (w0, w1) in windows.items()}
                r["assigned"] = na
                r["coverage_notes"] = coverage(Q, spots, wd, otm)
                r["avg_strike_otm"] = {wn: (sum(t["otm"] for t in tr if w0 <= t["sale_day"] <= w1) /
                                            max(1, len([t for t in tr if w0 <= t["sale_day"] <= w1]))) for wn, (w0, w1) in windows.items()}
                res[name] = r
                worst[name] = [dict(sale=str(t["sale_day"]), expiry=str(t["expiry"]), strike=t["strike"], spot=t["spot"],
                                    premium=t["premium"], net=t["net"], close_exp=t["close_exp"],
                                    move=(t["close_exp"] / t["spot"] - 1) if t["close_exp"] else None)
                               for t in sorted(tr, key=lambda t: t["net"])[:5]]
                for t in tr:
                    trades_all.append(dict(variant=name, **t))
    import pandas as pd
    pd.DataFrame(trades_all).to_csv(os.path.join(out, "strike_sweep_trades.csv"), index=False)
    json.dump(dict(results=res, worst=worst), open(os.path.join(out, "strike_sweep_summary.json"), "w"), indent=1, default=str)

    for n, r in res.items():
        print(n, "assigned", r["assigned"], "coverage:", r["coverage_notes"])
        for wn in windows:
            s = r[wn]; a = r["account"][wn]
            print("   %s: net %8.0f (%d) win %.0f%% avgW %6.0f avgL %7.0f L/W %s maxDD %7.0f  avgOTM %.1f%%  acct %+.0f bh %+.0f diff %+.0f" % (
                wn, s["net"], s["trades"], 100 * s["win_rate"], s["avg_win"], s["avg_loss"],
                "%.2f" % s["loss_win_ratio"] if s["loss_win_ratio"] is not None else "-", s["max_dd"],
                100 * r["avg_strike_otm"][wn], a["strategy_change"], a["bh_change"], a["diff"]))
    for n, ws in worst.items():
        if "104%" in n or "105%" in n:
            print("WORST", n)
            for w in ws:
                print("   sale %s exp %s K %g spot %.2f prem %.0f net %8.0f close %s move %s" % (
                    w["sale"], w["expiry"], w["strike"], w["spot"], w["premium"], w["net"], w["close_exp"] and round(w["close_exp"], 2),
                    w["move"] is not None and "%+.1f%%" % (100 * w["move"])))


if __name__ == "__main__":
    main()
