#!/usr/bin/env python3
"""John's biweekly variant: every second Monday at 10:00 ET sell 10 TSLA calls (1,000 shares) at 104% of spot for the
Friday after next (the 2nd weekly expiration, ~12 days out). Hold to expiry, no stops. Cycles do not overlap: the next
sale is the Monday right after the previous expiry. Both phases are run (phase A starts the week of Dec 9 2024, sold
Tue Dec 10 because the data starts Dec 10; phase B starts Monday Dec 16 2024).

Holiday rules: Monday closed -> sell Tuesday 10:00 ET. Expiry Friday closed -> the listed Thursday expiry (the data's
weekly expiry in the following week).
Quotes: 10:00 ET cbbo-1m cache reports/y2025/quotes_merged.csv (same as the Wednesday 10:00 scripts). Strike = first
listed strike >= 104% of spot passing strategy_backtest.good_quote. Fill = bid (primary) or mid.
Spot at 10:00: Yahoo 1-hour interpolation (reports/y2025/spots_merged.csv). Where Yahoo hourly has no bar
(Dec 10 2024, Feb 2 2026, Jul 13 2026) put-call parity from the 10:00 option quotes is used (spot_src = parity).
Settlement (same as the existing baseline): ITM at the expiry close -> bought back at the expiry-day 15:55 ask;
OTM -> expires worthless. Calls not yet expired at the end of the data (Dec 9 2026) are marked at the Dec 9 15:55 ask.
Commissions/fees: strategy_backtest.sell_net / buy_cost.
Account: 1,000 shares + cumulative option P&L kept as cash aside; buy-and-hold = 1,000 shares. Start Dec 31 2024 close.

  python3 backtest/biweekly_monday.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import wednesday_breakeven_buyback as wb  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "reports", "biweekly_monday")
QTY = 10
SHARES = 1000
OTM = 1.04
START_CLOSE = 403.84          # Dec 31 2024 close
TODAY_PX = 347.87             # TSLA price used for Dec 2026 in the recent tables
FIRST_MONDAY = date(2024, 12, 9)
LAST_MONDAY = date(2026, 12, 7)


def load():
    Q = th.Quotes(os.path.join(ROOT, "reports", "y2025", "quotes_merged.csv"))
    spots = th.load_spots(os.path.join(ROOT, "reports", "y2025", "spots_merged.csv"))
    par = wb.parity_spots(os.path.join(ROOT, "reports", "y2025", "quotes_merged.csv"))
    a = th.load_close(os.path.join(ROOT, "reports", "y2025", "tsla_daily_close.csv"))
    a.update(th.load_close(os.path.join(ROOT, "reports", "tsla_daily_close.csv")))
    return Q, spots, par, a


def sale_weeks(Q):
    days = set(Q.days)
    out = []
    mon = FIRST_MONDAY
    while mon <= LAST_MONDAY:
        sd = mon if mon in days else mon + timedelta(days=1)
        out.append((mon, sd if sd in days else None))
        mon += timedelta(days=7)
    return out


def run_phase(Q, spots, par, close, phase, fill):
    weeks = sale_weeks(Q)
    trades, notes = [], []
    for i, (mon, sd) in enumerate(weeks):
        if i % 2 != phase:
            continue
        if sd is None:
            notes.append((str(mon), "no sale day")); continue
        spot, src = spots.get((sd, "10:00")), "yahoo"
        if spot is None:
            spot, src = par.get((sd, "10:00")), "parity"
        if spot is None:
            notes.append((str(sd), "no spot")); continue
        exps = [e for e in Q.expiries(sd, "10:00") if sb.monday(e) == mon + timedelta(days=7)]
        if not exps:
            notes.append((str(sd), "no 2nd weekly expiry")); continue
        exp = exps[0]
        pick = None
        for k in Q.strikes(sd, "10:00", exp):
            if k >= OTM * spot:
                qq = Q.get(sd, "10:00", exp, k)
                if qq and sb.good_quote(*qq):
                    pick = (k, qq[0], qq[1]); break
        if not pick:
            ks = Q.strikes(sd, "10:00", exp)
            notes.append((str(sd), "no strike >= 104%% (max listed %s, target %.2f)" % (max(ks) if ks else None, OTM * spot)))
            continue
        k, b, a = pick
        px = b if fill == "bid" else round((a + b) / 2, 4)
        t = dict(phase="A" if phase == 0 else "B", fill_type=fill, monday=mon, sale_day=sd,
                 sale_dow=sd.strftime("%a"), expiry=exp, days_to_exp=(exp - sd).days, strike=k, spot=round(spot, 4),
                 spot_src=src, otm=round(k / spot - 1, 4), bid=b, ask=a, fill=px, premium=sb.sell_net(px, QTY),
                 exit_px=None, cost=0.0, status="open", close_exp=None, intrinsic=0.0)
        if exp in close and exp < Q.days[-1]:
            ce = close[exp]
            t["close_exp"] = ce
            t["intrinsic"] = max(ce - k, 0.0)
            if ce > k:
                qq = Q.get(exp, "15:55", exp, k)
                ask = qq[1] if qq and qq[1] > 0 else t["intrinsic"]
                t.update(exit_px=ask, cost=sb.buy_cost(ask, QTY), status="ITM")
            else:
                t.update(exit_px=0.0, cost=0.0, status="expired")
        else:
            last = Q.days[-1]
            qq = Q.get(last, "15:55", exp, k)
            ask = qq[1] if qq and qq[1] > 0 else 0.0
            t.update(exit_px=ask, cost=sb.buy_cost(ask, QTY) if ask > 0 else 0.0, status="open-mtm")
        t["net"] = t["premium"] - t["cost"]
        trades.append(t)
    return trades, notes


def stats(ts):
    nets = [t["net"] for t in ts]
    wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
    cum = peak = mdd = 0.0; mdd_at = None
    streak = best_streak = 0; streaks = []
    for t in sorted(ts, key=lambda t: t["expiry"]):
        cum += t["net"]; peak = max(peak, cum)
        if peak - cum > mdd:
            mdd, mdd_at = peak - cum, t["expiry"]
        if t["net"] <= 0:
            streak += 1
        else:
            if streak: streaks.append(streak)
            streak = 0
    if streak: streaks.append(streak)
    worst = min(ts, key=lambda t: t["net"]) if ts else None
    return OrderedDict(cycles=len(ts), net=round(sum(nets)), wins=len(wins), win_rate=round(len(wins) / len(ts), 3) if ts else 0,
                       avg_win=round(np.mean(wins)) if wins else 0, avg_loss=round(np.mean(losses)) if losses else 0,
                       worst=round(worst["net"]) if worst else 0,
                       worst_cycle=("%s -> %s K%g" % (worst["sale_day"], worst["expiry"], worst["strike"])) if worst else "",
                       max_dd=round(mdd), max_dd_at=str(mdd_at), longest_losing_streak=max(streaks) if streaks else 0,
                       itm=sum(t["status"] == "ITM" for t in ts), open=sum(t["status"] == "open-mtm" for t in ts),
                       premium_gross=round(sum(t["fill"] * QTY * 100 for t in ts)))


def year_of(d):
    return d.year


def monthly(trades, close):
    """Month-end rows from Jan 2025. Option P&L by expiry month (open calls in their expiry month)."""
    months = pd.period_range("2025-01", "2026-12", freq="M")
    rows = [OrderedDict(month="Start (Dec 31 24)", month_end=date(2024, 12, 31), tsla=START_CLOSE,
                        stock_value=SHARES * START_CLOSE, option_pl=None, option_total=0.0,
                        balance=SHARES * START_CLOSE, buy_hold=SHARES * START_CLOSE)]
    cum = 0.0
    for m in months:
        ts = [t for t in trades if pd.Period(t["expiry"], "M") == m]
        pl = sum(t["net"] for t in ts)
        cum += pl
        if m == pd.Period("2026-12", "M"):
            px, md = TODAY_PX, date(2026, 12, 10)
        else:
            ds = [d for d in close if pd.Period(d, "M") == m]
            md = max(ds); px = close[md]
        rows.append(OrderedDict(month=m.strftime("%b '%y") + ("*" if m == pd.Period("2026-12", "M") else ""),
                                month_end=md, tsla=round(px, 2), stock_value=round(SHARES * px),
                                option_pl=round(pl), option_total=round(cum), balance=round(SHARES * px + cum),
                                buy_hold=round(SHARES * px), cycles=len(ts)))
    return rows


def main():
    os.makedirs(OUT, exist_ok=True)
    Q, spots, par, close = load()
    all_rows, summary = [], OrderedDict()
    for phase in (0, 1):
        for fill in ("bid", "mid"):
            ts, notes = run_phase(Q, spots, par, close, phase, fill)
            name = "phase%s_%s" % ("A" if phase == 0 else "B", fill)
            all_rows += ts
            s = OrderedDict()
            for y in (2024, 2025, 2026):
                s[str(y)] = stats([t for t in ts if t["expiry"].year == y])
            s["all"] = stats(ts)
            s["notes"] = notes
            s["monthly"] = monthly(ts, close)
            summary[name] = s
    df = pd.DataFrame(all_rows)
    df.to_csv(os.path.join(OUT, "biweekly_monday_trades.csv"), index=False)
    json.dump(summary, open(os.path.join(OUT, "biweekly_monday_summary.json"), "w"), indent=1, default=str)
    for name, s in summary.items():
        print("==", name, "notes:", s["notes"])
        for y in ("2024", "2025", "2026", "all"):
            r = s[y]
            print("  %s: cycles %2d net %8d win %2d (%3.0f%%) avgW %6d avgL %7d worst %7d (%s) maxDD %7d (%s) streak %d ITM %d open %d" % (
                y, r["cycles"], r["net"], r["wins"], 100 * r["win_rate"], r["avg_win"], r["avg_loss"], r["worst"],
                r["worst_cycle"], r["max_dd"], r["max_dd_at"], r["longest_losing_streak"], r["itm"], r["open"]))
    for name in ("phaseA_bid", "phaseB_bid"):
        print("\nMonthly", name)
        for r in summary[name]["monthly"]:
            print("  %-18s %8.2f %10d %10s %10d %10d %10d" % (r["month"], r["tsla"], r["stock_value"],
                  "" if r["option_pl"] is None else r["option_pl"], r["option_total"], r["balance"], r["buy_hold"]))


if __name__ == "__main__":
    main()
