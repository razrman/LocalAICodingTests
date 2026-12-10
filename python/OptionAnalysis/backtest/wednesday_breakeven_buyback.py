#!/usr/bin/env python3
"""Wednesday breakeven buyback on top of the 10:00 ET hold-to-expiry runs (thursday_1000_hold.py / assignment_account.py).

On the Wednesday of expiry week (10:00 ET) check the call expiring that Friday:
  if TSLA spot >= strike + premium received per share -> buy it back at the Wednesday ask; otherwise hold to expiry.
The new weekly sale is unchanged. Sensitivity: the same check at the Wednesday 15:55 close, buying back at the 15:55 ask.

Spot: put-call parity from the cached raw cbbo-1m quotes at that minute (median of C - P + K over the 3 strikes nearest the
money, nearest expiry), which uses the option quotes themselves. The Yahoo 1-hour interpolation is also computed and the
number of checks where the two disagree on the trigger is reported.

Option-only P&L: premium (net of commissions/fees) - buyback cost. Account: as assignment_account.py (start 1,000 shares,
$0 cash; ITM expiry = 500 shares called away at the strike, rebought at the next session's open).
"""
import csv, json, os, statistics, sys
from collections import OrderedDict
from datetime import date, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import assignment_account as aa  # noqa: E402

QTY = 5


def parity_spots(path):
    q = pd.read_csv(path, dtype={"expiry": str})
    q = q[(q.bid_px_00 > 0) & (q.ask_px_00 > 0)].copy()
    q["mid"] = (q.bid_px_00 + q.ask_px_00) / 2
    rows = []
    for (d, h, e), g in q.groupby(["day", "hhmm", "expiry"]):
        c = g[g.right == "C"].groupby("strike").mid.median()
        p = g[g.right == "P"].groupby("strike").mid.median()
        ks = sorted(set(c.index) & set(p.index))
        if len(ks) < 3:
            continue
        est = {k: float(c[k] - p[k] + k) for k in ks}
        med = float(np.median(list(est.values())))
        near = sorted(ks, key=lambda k: abs(k - med))[:3]
        rows.append((date.fromisoformat(d), h, th.exp_date(e), float(np.median([est[k] for k in near]))))
    sp = pd.DataFrame(rows, columns=["day", "hhmm", "expiry", "parity"]).sort_values("expiry")
    sp = sp.groupby(["day", "hhmm"]).head(1)
    return {(r.day, r.hhmm): r.parity for r in sp.itertuples()}


def check_day(Q, expiry):
    """Wednesday of the expiry's week (previous trading day if Wednesday is closed)."""
    mon = sb.monday(expiry)
    wed = mon + timedelta(days=2)
    if wed in Q.days and wed < expiry:
        return wed
    cand = [d for d in Q.days if mon <= d < expiry and d.weekday() < 2]
    return max(cand) if cand else None


def apply_rule(trades, Q, spot_by, snap, close):
    """Returns new trade list with the breakeven buyback applied; keeps hold-to-expiry outcome for comparison."""
    out = []
    for t0 in trades:
        t = dict(t0)
        t["hold_status"] = t0["status"]
        t["hold_net"] = t0["net"]
        t["bb"] = False
        cd = check_day(Q, t["expiry"])
        t["check_day"] = cd
        if cd is not None and cd > t["sale_day"]:
            spot = spot_by.get((cd, snap))
            q = Q.get(cd, snap, t["expiry"], t["strike"])
            t["check_spot"] = spot
            t["breakeven"] = t["strike"] + t["fill"]
            if spot is not None and q is not None and spot >= t["strike"] + t["fill"]:
                ask = q[1]
                t["bb"] = True
                t["bb_ask"] = ask
                t["bb_day"] = cd
                t["status"] = "breakeven-buyback"
                t["exit_px"] = ask
                t["cost"] = sb.buy_cost(ask, QTY)
                t["net"] = t["premium"] - t["cost"]
        out.append(t)
    return out


def drawdown(trades):
    seq = sorted(trades, key=lambda t: ((t["bb_day"] if t["bb"] else t["expiry"]), t["sale_day"]))
    cum, peak, mdd = 0.0, 0.0, 0.0
    for t in seq:
        cum += t["net"]
        peak = max(peak, cum)
        mdd = max(mdd, peak - cum)
    return mdd


def option_stats(trades, w0, w1):
    ts = [t for t in trades if w0 <= t["sale_day"] <= w1]
    nets = [t["net"] for t in ts]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    bb = [t for t in ts if t["bb"]]
    # classification vs what holding to expiry would have done
    fa_worthless = [t for t in bb if t["hold_status"] == "expired"]
    saved = [t for t in bb if t["hold_status"] == "ITM" and t["net"] > t["hold_net"]]
    worse = [t for t in bb if t["hold_status"] == "ITM" and t["net"] <= t["hold_net"]]
    openbb = [t for t in bb if t["hold_status"] == "open-mtm"]
    return dict(trades=len(ts), net=sum(nets), win_rate=len(wins) / len(ts) if ts else 0,
                avg_win=statistics.mean(wins) if wins else 0.0, avg_loss=statistics.mean(losses) if losses else 0.0,
                buybacks=len(bb), bb_worthless_anyway=len(fa_worthless), bb_saved=len(saved), bb_worse=len(worse), bb_open=len(openbb),
                fa_cost=sum(t["net"] - t["hold_net"] for t in fa_worthless), saved_amt=sum(t["net"] - t["hold_net"] for t in saved),
                worse_amt=sum(t["net"] - t["hold_net"] for t in worse), max_dd=drawdown(ts),
                worst=sorted(ts, key=lambda t: t["net"])[:5])


def main():
    root = os.path.dirname(HERE)
    out = os.path.join(root, "reports")
    qpath = os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv")
    Q = th.Quotes(qpath)
    yahoo = th.load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    parity = parity_spots(qpath)
    close = th.load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    opens, closes = aa.load_ohlc(os.path.join(root, "reports", "tsla_daily_ohlc.csv"))
    A = (date(2026, 1, 7), date(2026, 10, 23))
    C = (Q.days[0], Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C)])

    results = OrderedDict()
    all_rows = []
    bb_log = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        for fill in ("bid", "mid"):
            base = th.run(Q, spots=spots_for_sale(yahoo), close=close, wd=wd, fill=fill)
            for t in base:
                t["bb"] = False
            variants = OrderedDict([
                ("hold to expiry", base),
                ("breakeven buyback Wed 10:00", apply_rule(base, Q, parity, "10:00", close)),
                ("breakeven buyback Wed 15:55", apply_rule(base, Q, parity, "15:55", close)),
            ])
            for vn, tr in variants.items():
                name = "%s sale, %s fill, %s" % (dname, fill, vn)
                r = {wn: option_stats(tr, w0, w1) for wn, (w0, w1) in windows.items()}
                # account, Monday-open rebuy
                rows, na = aa.account_series(tr, Q, opens, closes, "next_open", Q.days[0])
                r["account"] = {wn: aa.window_result(rows, w0, w1) for wn, (w0, w1) in windows.items()}
                r["assigned"] = na
                results[name] = r
                for t in tr:
                    all_rows.append(dict(variant=name, **{k: v for k, v in t.items() if k not in ()}))
                if vn != "hold to expiry":
                    for t in tr:
                        if t["bb"]:
                            bb_log.append(dict(variant=name, sale_day=t["sale_day"], check_day=t["check_day"], expiry=t["expiry"],
                                               strike=t["strike"], fill=t["fill"], breakeven=t["breakeven"], check_spot=t["check_spot"],
                                               bb_ask=t["bb_ask"], bb_net=t["net"], hold_status=t["hold_status"], hold_net=t["hold_net"],
                                               effect=t["net"] - t["hold_net"], close_exp=t["close_exp"]))
                # disagreement parity vs yahoo on the trigger
    # trigger disagreement
    disagree = {}
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        base = th.run(Q, spots=spots_for_sale(yahoo), close=close, wd=wd, fill="bid")
        for t in base:
            t["bb"] = False
        for snap in ("10:00", "15:55"):
            a_ = apply_rule(base, Q, parity, snap, close)
            b_ = apply_rule(base, Q, yahoo, snap, close)
            diff = [(x["sale_day"], x["expiry"]) for x, y in zip(a_, b_) if x["bb"] != y["bb"]]
            disagree["%s sale, %s" % (dname, snap)] = dict(parity_triggers=sum(x["bb"] for x in a_), yahoo_triggers=sum(x["bb"] for x in b_),
                                                          differ=len(diff), weeks=[str(d[0]) for d in diff])
    pd.DataFrame(all_rows).to_csv(os.path.join(out, "wed_breakeven_trades.csv"), index=False)
    pd.DataFrame(bb_log).to_csv(os.path.join(out, "wed_breakeven_buybacks.csv"), index=False)
    json.dump(dict(results={k: {kk: vv for kk, vv in v.items()} for k, v in results.items()}, disagree=disagree),
              open(os.path.join(out, "wed_breakeven_summary.json"), "w"), indent=1, default=str)

    for n, r in results.items():
        print(n)
        for wn in windows:
            s = r[wn]
            a = r["account"][wn]
            print("   %s: option net %8.0f (%d) win %.0f%%  buybacks %d [worthless anyway %d (cost %.0f), saved %d (+%.0f), worse %d (%.0f), open %d]  maxDD %.0f | account vs B&H: strat %+.0f B&H %+.0f diff %+.0f" % (
                wn, s["net"], s["trades"], 100 * s["win_rate"], s["buybacks"], s["bb_worthless_anyway"], s["fa_cost"], s["bb_saved"], s["saved_amt"],
                s["bb_worse"], s["worse_amt"], s["bb_open"], s["max_dd"], a["strategy_change"], a["bh_change"], a["diff"]))
        for w in r["A"]["worst"]:
            pass
    print("DISAGREE", disagree)
    print("BUYBACK LOG (bid)")
    for b in bb_log:
        if "bid" in b["variant"]:
            print("  %-50s sold %s check %s exp %s K %g fill %.2f BE %.2f spot %.2f ask %.2f | bb net %8.0f | hold %-8s %8.0f | effect %+8.0f" % (
                b["variant"], b["sale_day"], b["check_day"], b["expiry"], b["strike"], b["fill"], b["breakeven"], b["check_spot"], b["bb_ask"],
                b["bb_net"], b["hold_status"], b["hold_net"], b["effect"]))


def spots_for_sale(yahoo):
    return yahoo


if __name__ == "__main__":
    main()
