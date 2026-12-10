#!/usr/bin/env python3
"""High-fear variants on the plain 10:00 ET hold-to-expiry rule (5 contracts, 1,000 shares, base strike 104%).

John approved testing: the big losses were sold in high-fear weeks (low F&G), before sharp rebounds, so widen the strike
or sit out when fear is high. Hindsight caveat: the idea came from looking at this same year's losses.
Signals at the sale moment (no lookahead), from fg_indicator.py: F&G score (with the IV component) and the 5-day return
to the 10:00 spot (raw_ret5).
Variants (Wednesday and Thursday sales, bid and mid):
  1. Widen: F&G <= L -> strike H, else 104%.  L in {30, 40, 45}, H in {106, 107, 108, 110}.
  2. Skip:  F&G <= L -> no sale that week (the previous call still expires normally).  L in {30, 40, 45}.
  3. Drop trigger: 5-day return <= D -> widen to 107/110% or skip.  D in {-3, -5, -7}%.
  4. Combined: low-fear widen + high-greed widen (F&G >= 60 -> 106/108%) as one extra variant.
Baselines: fixed 104%, 105%, and fixed 106-110%.
Windows: A (sales Jan 7-Oct 23 2026), C (full data year), H1 (to Jun 7 2026), H2 (from Jun 8 2026).
Per-level trades from strike_distance_sweep.run_otm; account vs buy-and-hold from assignment_account (Monday-open rebuy).

  python3 backtest/fear_widen_skip.py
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
SKIP = "skip"


def rules():
    r = OrderedDict()
    for lv in (104, 105, 106, 107, 108, 110):
        r["fixed %d%%" % lv] = ("fixed", lv)
    for L in (30, 40, 45):
        for H in (106, 107, 108, 110):
            r["widen: F&G<=%d -> %d%%" % (L, H)] = ("fear_widen", (L, H))
    for L in (30, 40, 45):
        r["skip: F&G<=%d" % L] = ("fear_skip", L)
    for D in (-3, -5, -7):
        for H in (107, 110):
            r["widen: 5d<=%d%% -> %d%%" % (D, H)] = ("drop_widen", (D, H))
        r["skip: 5d<=%d%%" % D] = ("drop_skip", D)
    for L in (30, 40, 45):
        for H in (107, 108, 110):
            r["combined: F&G<=%d -> %d%%, F&G>=60 -> 106%%" % (L, H)] = ("comb", (L, H, 106))
            r["combined: F&G<=%d -> %d%%, F&G>=60 -> 108%%" % (L, H)] = ("comb", (L, H, 108))
    return r


def decide(rule, f, r5):
    """Return target level (int) or SKIP."""
    kind, p = rule
    if kind == "fixed":
        return p
    if kind == "fear_widen":
        L, H = p
        return H if f <= L else 104
    if kind == "fear_skip":
        return SKIP if f <= p else 104
    if kind == "drop_widen":
        D, H = p
        return H if r5 <= D else 104
    if kind == "drop_skip":
        return SKIP if r5 <= p else 104
    if kind == "comb":
        L, H, G = p
        if f <= L:
            return H
        return G if f >= 60 else 104
    raise ValueError(kind)


def build_trades(level_trades, sig, rule):
    """sig: sale_day -> (fg, ret5). Returns list of per-week records; skipped weeks kept with net 0 and skipped=True."""
    out = []
    base = {t["sale_day"]: t for t in level_trades[104]}
    for d in sorted(base):
        f, r5 = sig[d]
        tgt = decide(rule, f, r5)
        b = base[d]
        if tgt == SKIP:
            t = dict(b)
            t.update(premium=0.0, cost=0.0, net=0.0, status="skipped", skipped=True, strike=None, target_level=SKIP)
        else:
            t = next((x for x in level_trades[tgt] if x["sale_day"] == d), None)
            if t is None:
                t = b; tgt = 104
            t = dict(t); t["skipped"] = False; t["target_level"] = tgt
        t["fg"] = f; t["ret5"] = r5
        t["base_net"] = b["net"]; t["base_premium"] = b["premium"]; t["base_strike"] = b["strike"]
        t["affected"] = t["skipped"] or (t["strike"] != b["strike"])
        out.append(t)
    return out


def window_stats(recs, w0, w1, avg_spot):
    inside = [t for t in recs if w0 <= t["sale_day"] <= w1]
    traded = [t for t in inside if not t["skipped"]]
    s = th.stats(traded, w0, w1, avg_spot)          # drawdown on realized trades by expiry
    s["weeks"] = len(inside)
    s["weeks_traded"] = len(traded)
    s["weeks_skipped"] = len(inside) - len(traded)
    s["loss_win_ratio"] = sd.ratio(s)
    aff = [t for t in inside if t["affected"]]
    # skipped weeks: a skipped loser is a loss saved, a skipped winner is premium given up (classified by the 104% result)
    lose = [t for t in aff if t["base_net"] <= 0 or (not t["skipped"] and t["net"] <= 0)]
    win = [t for t in aff if t["base_net"] > 0 and (t["skipped"] or t["net"] > 0)]
    s.update(affected=len(aff), losing_affected=len(lose), saved_in_losing=sum(t["net"] - t["base_net"] for t in lose),
             winning_affected=len(win), given_up_in_winning=sum(t["net"] - t["base_net"] for t in win),
             flips_loss_to_win=sum(1 for t in aff if t["base_net"] <= 0 < t["net"]),
             flips_win_to_loss=sum(1 for t in aff if t["net"] <= 0 < t["base_net"]),
             losing_to_zero=sum(1 for t in aff if t["skipped"] and t["base_net"] <= 0))
    return s


def main():
    root = os.path.dirname(HERE)
    out = os.path.join(root, "reports", "fg")
    Q = th.Quotes(os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv"))
    spots = th.load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    close = th.load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    opens, closes = aa.load_ohlc(os.path.join(root, "reports", "tsla_daily_ohlc.csv"))
    fgs = fg.build(Q)
    A = (date(2026, 1, 7), date(2026, 10, 23))
    C = (Q.days[0], Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C), ("H1", (Q.days[0], date(2026, 6, 7))), ("H2", (SPLIT, Q.days[-1]))])
    avg_spot = {wn: sum(c for d, c in close.items() if w0 <= d <= w1) / max(1, len([c for d, c in close.items() if w0 <= d <= w1]))
                for wn, (w0, w1) in windows.items()}
    results = OrderedDict()
    all_rows = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        g = fgs[fgs.sale_day_name == dname]
        sig = {r.sale_day: (r.fg, r.raw_ret5) for r in g.itertuples()}
        for fill in ("bid", "mid"):
            lt = {round(100 * o): sd.run_otm(Q, spots, close, wd, fill, o) for o in LEVELS}
            for rname, rule in rules().items():
                recs = build_trades(lt, sig, rule)
                name = "%s | %s | %s" % (dname, fill, rname)
                r = {wn: window_stats(recs, w0, w1, avg_spot[wn]) for wn, (w0, w1) in windows.items()}
                traded = [t for t in recs if not t["skipped"]]
                rows, na = aa.account_series(traded, Q, opens, closes, "next_open", Q.days[0])
                r["account"] = {wn: aa.window_result(rows, w0, w1) for wn, (w0, w1) in (("A", A), ("C", C))}
                results[name] = r
                for t in recs:
                    all_rows.append(dict(variant=name, **t))
    pd.DataFrame(all_rows).to_csv(os.path.join(out, "fear_widen_skip_trades.csv"), index=False)
    json.dump(results, open(os.path.join(out, "fear_widen_skip_summary.json"), "w"), indent=1, default=str)
    for n, r in results.items():
        print(n)
        for wn in windows:
            s = r[wn]
            print("   %s: net %8.0f traded %2d/%2d win %.0f%% avgW %6.0f avgL %7.0f L/W %s maxDD %7.0f | affected %2d losing %2d saved %+7.0f winning %2d gaveup %+7.0f" % (
                wn, s["net"], s["weeks_traded"], s["weeks"], 100 * s["win_rate"], s["avg_win"], s["avg_loss"],
                "%.2f" % s["loss_win_ratio"] if s["loss_win_ratio"] else "-", s["max_dd"], s["affected"], s["losing_affected"],
                s["saved_in_losing"], s["winning_affected"], s["given_up_in_winning"]))
        for wn in ("A", "C"):
            a = r["account"][wn]
            print("   acct %s: strategy %+.0f bh %+.0f diff %+.0f" % (wn, a["strategy_change"], a["bh_change"], a["diff"]))


if __name__ == "__main__":
    main()
