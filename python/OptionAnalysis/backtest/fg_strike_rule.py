#!/usr/bin/env python3
"""Fear/greed-adjusted strike on the plain 10:00 ET hold-to-expiry rule (5 contracts, 1,000 shares, no stops/buybacks).

John: "possibly looking at the momentum and vary the OTM higher when fear greed is substantially above 50".
Base strike 104% of spot; if the fear/greed score at the sale moment (fg_indicator.py) is >= T, use a farther strike H.
Grid T in {60, 65, 70, 75}, H in {106, 107, 108, 110}; two-tier (>=60 -> 106%, >=75 -> 108%); one optional variant that
also moves closer (103%) when the score is <= 40. Wednesday and Thursday sales, bid and mid.
Per-level trades come from strike_distance_sweep.run_otm (same engine as thursday_1000_hold.py).

  python3 backtest/fg_strike_rule.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import thursday_1000_hold as th  # noqa: E402
import assignment_account as aa  # noqa: E402
import strike_distance_sweep as sd  # noqa: E402
import fg_indicator as fg  # noqa: E402

LEVELS = [1.03, 1.04, 1.05, 1.06, 1.07, 1.08, 1.10]
SPLIT = date(2026, 6, 8)


def rules():
    r = OrderedDict()
    for lv in (103, 104, 105):
        r["fixed %d%%" % lv] = ("fixed", lv)
    for T in (60, 65, 70, 75):
        for H in (106, 107, 108, 110):
            r["F&G>=%d -> %d%%" % (T, H)] = ("one", (T, H))
    r["two-tier >=60 -> 106%, >=75 -> 108%"] = ("two", None)
    r["optional: <=40 -> 103%, >=60 -> 106%, >=75 -> 108%"] = ("lowcloser", None)
    return r


def target(rule, score):
    kind, p = rule
    if kind == "fixed":
        return p
    if kind == "one":
        T, H = p
        return H if score >= T else 104
    if kind == "two":
        return 108 if score >= 75 else (106 if score >= 60 else 104)
    if kind == "lowcloser":
        if score >= 75:
            return 108
        if score >= 60:
            return 106
        return 103 if score <= 40 else 104
    raise ValueError(kind)


def pick_trades(level_trades, scores, rule):
    out = []
    base = {t["sale_day"]: t for t in level_trades[104]}
    for d in sorted(base):
        lv = target(rule, scores[d])
        t = next((x for x in level_trades[lv] if x["sale_day"] == d), None)
        if t is None:      # far strike missing: fall back to base
            t = base[d]; lv = 104
        t = dict(t)
        t["fg"] = scores[d]
        t["target_level"] = lv
        t["moved"] = t["strike"] != base[d]["strike"]
        t["base_net"] = base[d]["net"]
        t["base_premium"] = base[d]["premium"]
        out.append(t)
    return out


def moved_stats(tr, w0, w1):
    ts = [t for t in tr if w0 <= t["sale_day"] <= w1 and t["moved"]]
    lose = [t for t in ts if t["base_net"] <= 0 or t["net"] <= 0]
    win = [t for t in ts if t["base_net"] > 0 and t["net"] > 0]
    return dict(moved=len(ts), moved_out=sum(1 for t in ts if t["target_level"] > 104), moved_in=sum(1 for t in ts if t["target_level"] < 104),
                losing_weeks_affected=len(lose), saved_in_losing=sum(t["net"] - t["base_net"] for t in lose),
                winning_weeks_affected=len(win), given_up_in_winning=sum(t["net"] - t["base_net"] for t in win),
                premium_change=sum(t["premium"] - t["base_premium"] for t in ts),
                flips_loss_to_win=sum(1 for t in ts if t["base_net"] <= 0 < t["net"]),
                flips_win_to_loss=sum(1 for t in ts if t["net"] <= 0 < t["base_net"]))


def main():
    root = os.path.dirname(HERE)
    out = os.path.join(root, "reports", "fg")
    Q = th.Quotes(os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv"))
    spots = th.load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    close = th.load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    opens, closes = aa.load_ohlc(os.path.join(root, "reports", "tsla_daily_ohlc.csv"))
    fgs = fg.build(Q)
    fgs.to_csv(os.path.join(out, "fg_sale_days.csv"), index=False)
    A = (date(2026, 1, 7), date(2026, 10, 23))
    C = (Q.days[0], Q.days[-1])
    H1 = (Q.days[0], date(2026, 6, 7))
    H2 = (SPLIT, Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C), ("H1", H1), ("H2", H2)])
    avg_spot = {wn: sum(c for d, c in close.items() if w0 <= d <= w1) / max(1, len([c for d, c in close.items() if w0 <= d <= w1]))
                for wn, (w0, w1) in windows.items()}
    results = OrderedDict()
    all_trades = []
    score_variants = OrderedDict([("fg", "F&G with IV"), ("fg_price_only", "F&G price-only")])
    for sv in score_variants:
        for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
            scores = {r.sale_day: getattr(r, sv) for r in fgs[fgs.sale_day_name == dname].itertuples()}
            for fill in ("bid", "mid"):
                lt = {round(100 * o): sd.run_otm(Q, spots, close, wd, fill, o) for o in LEVELS}
                for rname, rule in rules().items():
                    if sv != "fg" and rule[0] == "fixed":
                        continue
                    tr = pick_trades(lt, scores, rule)
                    name = "%s | %s | %s" % (dname, fill, rname)
                    if sv != "fg":
                        name += " | price-only score"
                    r = {}
                    for wn, (w0, w1) in windows.items():
                        s = th.stats(tr, w0, w1, avg_spot[wn])
                        s["loss_win_ratio"] = sd.ratio(s)
                        s.update(moved_stats(tr, w0, w1))
                        r[wn] = s
                    rows, na = aa.account_series(tr, Q, opens, closes, "next_open", Q.days[0])
                    r["account"] = {wn: aa.window_result(rows, w0, w1) for wn, (w0, w1) in (("A", A), ("C", C))}
                    results[name] = r
                    for t in tr:
                        all_trades.append(dict(variant=name, **t))
    pd.DataFrame(all_trades).to_csv(os.path.join(out, "fg_strike_trades.csv"), index=False)
    json.dump(results, open(os.path.join(out, "fg_strike_summary.json"), "w"), indent=1, default=str)
    for n, r in results.items():
        print(n)
        for wn in windows:
            s = r[wn]
            print("   %s: net %8.0f (%d) win %.0f%% avgW %6.0f avgL %7.0f L/W %s maxDD %7.0f | moved %d (out %d in %d) losing-affected %d saved %+7.0f winning-affected %d gaveup %+7.0f flips L->W %d W->L %d" % (
                wn, s["net"], s["trades"], 100 * s["win_rate"], s["avg_win"], s["avg_loss"],
                "%.2f" % s["loss_win_ratio"] if s["loss_win_ratio"] else "-", s["max_dd"], s["moved"], s["moved_out"], s["moved_in"],
                s["losing_weeks_affected"], s["saved_in_losing"], s["winning_weeks_affected"], s["given_up_in_winning"],
                s["flips_loss_to_win"], s["flips_win_to_loss"]))
        for wn in ("A", "C"):
            a = r["account"][wn]
            print("   acct %s: strategy %+.0f bh %+.0f diff %+.0f" % (wn, a["strategy_change"], a["bh_change"], a["diff"]))


if __name__ == "__main__":
    main()
