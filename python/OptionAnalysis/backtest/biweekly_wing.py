#!/usr/bin/env python3
"""Protective long call ("wing") on top of the biweekly Monday 10-contract 104% short call (biweekly_monday.py):
a bear call spread against the 1,000 shares.

Each cycle (same sale moment 10:00 ET, same expiry, 10 contracts): sell the 104% call, buy a higher call at 106%, 108%
or 110% of spot (first listed strike at or above that level). Primary pricing: short sold at the bid, wing bought at the
ask. Mid version: both legs at mid. Short leg at expiry: as biweekly_monday.py (ITM bought back at the expiry-day 15:55
ask, OTM worthless, open marked at the Dec 9 2026 15:55 ask). Wing at expiry: if ITM (expiry close above the wing strike)
it is sold at the expiry-day 15:55 bid; otherwise it expires worthless. Open wing at the end: marked at the Dec 9 15:55 bid.
Fees per leg: strategy_backtest.buy_cost for buys, sell_net for sells.
Wing strike rule: first listed strike >= level, stepping up only if the quote is missing/zero (flagged). Quotes that fail
the spread-quality check are still used (they are real two-sided quotes) and flagged "wide".

  python3 backtest/biweekly_wing.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import biweekly_monday as bm  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "reports", "biweekly_monday", "wing")
QTY = 10
WINGS = (1.06, 1.08, 1.10)


def wing_pick(Q, sd, exp, spot, level):
    ks = Q.strikes(sd, "10:00", exp)
    above = [k for k in ks if k >= level * spot]
    flags = []
    for j, k in enumerate(above):
        qq = Q.get(sd, "10:00", exp, k)
        if qq and qq[0] > 0 and qq[1] > 0:
            if j > 0:
                flags.append("stepped up %d strike(s)" % j)
            if not sb.good_quote(*qq):
                flags.append("wide")
            return k, qq[0], qq[1], flags
    return None, None, None, ["missing"]


def leg_exit_sell(Q, exp, k, close, last):
    """Value received for a long call at expiry: 15:55 bid if ITM on the close; 0 if OTM; open: last 15:55 bid."""
    if exp in close and exp < last:
        ce = close[exp]
        if ce > k:
            qq = Q.get(exp, "15:55", exp, k)
            bid = qq[0] if qq and qq[0] is not None and not pd.isna(qq[0]) and qq[0] > 0 else max(ce - k, 0.0)
            return bid, sb.sell_net(bid, QTY) if bid > 0 else 0.0, "ITM"
        return 0.0, 0.0, "expired"
    qq = Q.get(last, "15:55", exp, k)
    bid = qq[0] if qq and qq[0] is not None and not pd.isna(qq[0]) and qq[0] > 0 else 0.0
    return bid, sb.sell_net(bid, QTY) if bid > 0 else 0.0, "open-mtm"


def build(Q, close):
    base = pd.read_csv(os.path.join(ROOT, "reports", "biweekly_monday", "biweekly_monday_trades.csv"))
    last = Q.days[-1]
    rows = []
    for r in base.itertuples():
        sd, exp = date.fromisoformat(r.sale_day), date.fromisoformat(r.expiry)
        common = dict(phase=r.phase, fill_type=r.fill_type, sale_day=sd, expiry=exp, spot=r.spot, short_strike=r.strike,
                      short_fill=r.fill, short_premium=r.premium, short_exit_px=r.exit_px, short_cost=r.cost,
                      short_status=r.status, close_exp=r.close_exp)
        rows.append(dict(common, wing="none", wing_strike=None, wing_px=None, wing_cost=0.0, wing_exit_px=None,
                         wing_proceeds=0.0, wing_status="", wing_flags="", net=r.net))
        for w in WINGS:
            k, b, a, flags = wing_pick(Q, sd, exp, r.spot, w)
            if k is None:
                rows.append(dict(common, wing="%d" % round(w * 100), wing_strike=None, net=None, wing_flags="missing"))
                continue
            px = a if r.fill_type == "bid" else round((a + b) / 2, 4)
            wcost = sb.buy_cost(px, QTY)
            xp, proceeds, st = leg_exit_sell(Q, exp, k, close, last)
            rows.append(dict(common, wing="%d" % round(w * 100), wing_strike=k, wing_bid=b, wing_ask=a, wing_px=px,
                             wing_cost=wcost, wing_exit_px=xp, wing_proceeds=proceeds, wing_status=st,
                             wing_flags=";".join(flags), net=r.premium - r.cost - wcost + proceeds))
    return pd.DataFrame(rows)


def stats(g):
    g = g.dropna(subset=["net"]).sort_values("expiry")
    nets = g.net.tolist()
    wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
    cum = peak = mdd = 0.0; mdd_at = None
    streak = 0; streaks = []
    for e, x in zip(g.expiry, nets):
        cum += x; peak = max(peak, cum)
        if peak - cum > mdd:
            mdd, mdd_at = peak - cum, e
        if x <= 0: streak += 1
        else:
            if streak: streaks.append(streak)
            streak = 0
    if streak: streaks.append(streak)
    wi = g.loc[g.net.idxmin()] if len(g) else None
    wc = g.wing_cost.fillna(0)
    prem = g.short_fill * QTY * 100
    return OrderedDict(cycles=len(g), net=round(sum(nets)), wins=len(wins), losses=len(losses),
                       win_rate=round(len(wins) / len(g), 3) if len(g) else 0,
                       avg_win=round(np.mean(wins)) if wins else 0, avg_loss=round(np.mean(losses)) if losses else 0,
                       worst=round(wi.net) if wi is not None else 0,
                       worst_cycle=("%s -> %s" % (wi.sale_day, wi.expiry)) if wi is not None else "",
                       max_dd=round(mdd), max_dd_at=str(mdd_at), longest_losing_streak=max(streaks) if streaks else 0,
                       avg_wing_cost=round(wc.mean()) if len(g) else 0,
                       wing_cost_pct_of_premium=round(100 * wc.sum() / prem.sum(), 1) if len(g) else 0,
                       gross_premium=round(prem.sum()))


def main():
    os.makedirs(OUT, exist_ok=True)
    Q, spots, par, close = bm.load()
    df = build(Q, close)
    df.to_csv(os.path.join(OUT, "wing_trades.csv"), index=False)
    summary = OrderedDict()
    for fill in ("bid", "mid"):
        for wing in ("none", "106", "108", "110"):
            for phase in ("A", "B"):
                g = df[(df.fill_type == fill) & (df.wing == wing) & (df.phase == phase)].copy()
                g["yr"] = pd.to_datetime(g.expiry).dt.year
                s = OrderedDict()
                for y in (2025, 2026):
                    s[str(y)] = stats(g[g.yr == y])
                s["two_year"] = stats(g[g.yr.isin([2025, 2026])])
                summary["%s|%s|%s" % (fill, wing, phase)] = s
    json.dump(summary, open(os.path.join(OUT, "wing_summary.json"), "w"), indent=1, default=str)
    print("%-14s | %8s %8s %8s | cyc win  avgW    avgL    worst              maxDD  strk | wing$/cyc  wing%%prem" % ("fill|wing|phase", "2025", "2026", "2yr"))
    for k, s in summary.items():
        a, b, t = s["2025"], s["2026"], s["two_year"]
        print("%-14s | %8d %8d %8d | %3d %3d %6d %7d %7d %-16s %6d %3d | %6d %6.1f%%" % (
            k, a["net"], b["net"], t["net"], t["cycles"], t["wins"], t["avg_win"], t["avg_loss"], t["worst"], t["worst_cycle"],
            t["max_dd"], t["longest_losing_streak"], t["avg_wing_cost"], t["wing_cost_pct_of_premium"]))
    fl = df[(df.wing != "none") & (df.wing_flags.fillna("") != "")]
    print("\nwing flags:")
    print(fl[["phase", "fill_type", "sale_day", "wing", "wing_strike", "wing_bid", "wing_ask", "wing_flags"]].to_string())


if __name__ == "__main__":
    main()
