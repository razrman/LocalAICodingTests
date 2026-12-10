#!/usr/bin/env python3
"""John's every-other-Wednesday 8-contract rule, held to expiry (no buyback before expiry).

Every other Wednesday at 10:00 ET (next trading day if Wednesday is a holiday) sell 8 TSLA calls at the bid, strike =
first listed strike >= 104% of spot, expiring the Friday of the FOLLOWING week (~9 days out; same expiry choice as
wed_roll8.py / biweekly_monday.py). Hold to expiry: OTM -> keep the premium; ITM (expiry close above strike) -> bought
back at the expiry-day 15:55 ask (same as biweekly_monday.py). The next batch is sold on the Wednesday after the previous
expiry, so batches never overlap (a 2-week cycle).
Two starting offsets: phase A = first Wednesday in the data (Dec 11 2024), phase B = one week later (Dec 18 2024).
Reported as a low-to-high range, not as two strategies.
Open batches at the end of the data (Dec 9 2026) are marked at the Dec 9 2026 15:55 ask (mid in the mid run).
Fills: primary = sell at bid, buy back (ITM) at ask. Sensitivity = both at mid.
Quotes: 10:00 ET cbbo-1m cache reports/y2025/quotes_merged.csv (loaders from biweekly_monday.py). Spot: Yahoo hourly
(reports/y2025/spots_merged.csv), put-call parity fallback. Fees: strategy_backtest.sell_net / buy_cost, qty 8.
P&L grouped by SALE year / sale month. Drawdown on cumulative P&L ordered by the date a cycle is closed.

  python3 backtest/wed_biweekly8.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import biweekly_monday as bm  # noqa: E402
import wed_roll8 as wr  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "reports", "wed_biweekly8")
QTY = 8
OTM = 1.04


def run_phase(Q, spots, par, close, phase, fill):
    sales, notes = wr.sale_days(Q)
    last = Q.days[-1]
    trades, prev_exp = [], None
    for i, (wed, sd) in enumerate(sales):
        if i % 2 != phase:
            continue
        if prev_exp is not None and sd <= prev_exp:
            notes.append((str(sd), "skipped: previous batch not expired")); continue
        spot, src = spots.get((sd, "10:00")), "yahoo"
        if spot is None:
            spot, src = par.get((sd, "10:00")), "parity"
        if spot is None:
            notes.append((str(sd), "no spot")); continue
        exps = [e for e in Q.expiries(sd, "10:00") if sb.monday(e) == sb.monday(sd) + timedelta(days=7)]
        if not exps:
            notes.append((str(sd), "no following-week expiry")); continue
        exp = exps[0]
        pick = None
        for k in Q.strikes(sd, "10:00", exp):
            if k >= OTM * spot:
                qq = Q.get(sd, "10:00", exp, k)
                if qq and sb.good_quote(*qq):
                    pick = (k, qq[0], qq[1]); break
        if not pick:
            notes.append((str(sd), "no strike >= 104%")); continue
        k, b, a = pick
        px = b if fill == "bid" else round((a + b) / 2, 4)
        t = dict(phase="A" if phase == 0 else "B", fill_type=fill, wed=wed, sale_day=sd, sale_dow=sd.strftime("%a"),
                 expiry=exp, days_to_exp=(exp - sd).days, strike=k, spot=round(spot, 4), spot_src=src,
                 otm=round(k / spot - 1, 4), bid=b, ask=a, fill=px, premium=sb.sell_net(px, QTY),
                 close_day=None, expiry_close=None, intrinsic=0.0, exit_bid=None, exit_ask=None, exit_px=None,
                 cost=0.0, status="", quote_note="")
        if exp in close and exp < last:
            ce = close[exp]
            t["close_day"] = exp
            t["expiry_close"] = ce
            t["intrinsic"] = max(ce - k, 0.0)
            if ce > k:
                qq = Q.get(exp, "15:55", exp, k)
                if qq and qq[1] > 0:
                    bid, ask = qq
                else:
                    bid = ask = t["intrinsic"]
                    t["quote_note"] = "expiry 15:55 quote missing; intrinsic used"
                t["exit_bid"], t["exit_ask"] = bid, ask
                e = ask if fill == "bid" else round((ask + bid) / 2, 4)
                t.update(exit_px=e, cost=sb.buy_cost(e, QTY), status="ITM")
            else:
                t.update(exit_px=0.0, cost=0.0, status="expired")
        else:
            qq = Q.get(last, "15:55", exp, k)
            t["close_day"] = last
            if qq and qq[1] > 0:
                bid, ask = qq
            else:
                bid = ask = 0.0
                t["quote_note"] = "no 15:55 quote on last day"
            t["exit_bid"], t["exit_ask"] = bid, ask
            e = ask if fill == "bid" else round((ask + bid) / 2, 4)
            t.update(exit_px=e, cost=sb.buy_cost(e, QTY) if e > 0 else 0.0, status="open-mtm")
            t["quote_note"] = (t["quote_note"] + "; " if t["quote_note"] else "") + "marked at %s 15:55" % last
        t["net"] = t["premium"] - t["cost"]
        prev_exp = exp
        trades.append(t)
    return trades, notes


def stats(ts):
    nets = [t["net"] for t in ts]
    wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
    cum = peak = mdd = 0.0; mdd_at = pk_at = mdd_peak_at = "start"
    for t in sorted(ts, key=lambda t: t["close_day"]):
        cum += t["net"]
        if cum > peak:
            peak, pk_at = cum, t["close_day"]
        if peak - cum > mdd:
            mdd, mdd_at, mdd_peak_at = peak - cum, t["close_day"], pk_at
    worst5 = sorted(ts, key=lambda t: t["net"])[:5]
    streak = best = 0
    for t in sorted(ts, key=lambda t: t["sale_day"]):
        streak = streak + 1 if t["net"] <= 0 else 0
        best = max(best, streak)
    return OrderedDict(
        cycles=len(ts), net=round(sum(nets)), won=len(wins), lost=len(losses),
        win_rate=round(len(wins) / len(ts), 3) if ts else 0,
        avg_win=round(np.mean(wins)) if wins else 0, avg_loss=round(np.mean(losses)) if losses else 0,
        avg_net_premium_per_cycle=round(np.mean([t["premium"] for t in ts])) if ts else 0,
        avg_buyback_cost_per_cycle=round(np.mean([t["cost"] for t in ts])) if ts else 0,
        itm=sum(t["status"] == "ITM" for t in ts), open=sum(t["status"] == "open-mtm" for t in ts),
        worst5=[dict(sale_day=str(t["sale_day"]), expiry=str(t["expiry"]), strike=t["strike"], net=round(t["net"]),
                     status=t["status"]) for t in worst5],
        max_drawdown=round(mdd), max_dd_at=str(mdd_at), max_dd_peak_at=str(mdd_peak_at), longest_losing_streak=best)


def monthly(ts):
    rows, cum = [], 0.0
    for m in pd.period_range(min(t["sale_day"] for t in ts), max(t["sale_day"] for t in ts), freq="M"):
        x = [t for t in ts if pd.Period(t["sale_day"], "M") == m]
        pl = sum(t["net"] for t in x); cum += pl
        rows.append(OrderedDict(sale_month=str(m), cycles=len(x), pl=round(pl), cumulative=round(cum)))
    return rows


def rng(a, b):
    return [min(a, b), max(a, b)]


def main():
    os.makedirs(OUT, exist_ok=True)
    Q, spots, par, close = bm.load()
    allt, summary = [], OrderedDict()
    for fill in ("bid", "mid"):
        for phase in (0, 1):
            ts, notes = run_phase(Q, spots, par, close, phase, fill)
            allt += ts
            s = OrderedDict()
            for lab, f in (("2024_stub", lambda t: t["sale_day"].year == 2024),
                           ("2025", lambda t: t["sale_day"].year == 2025),
                           ("2026", lambda t: t["sale_day"].year == 2026),
                           ("2025_2026", lambda t: t["sale_day"].year >= 2025),
                           ("all", lambda t: True)):
                x = [t for t in ts if f(t)]
                if x:
                    s[lab] = stats(x)
            s["notes"] = notes
            s["quote_notes"] = [(str(t["sale_day"]), t["quote_note"]) for t in ts if t["quote_note"]]
            s["monthly"] = monthly(ts)
            summary["phase%s_%s" % ("A" if phase == 0 else "B", fill)] = s
    ranges = OrderedDict()
    for fill in ("bid", "mid"):
        a, b = summary["phaseA_%s" % fill], summary["phaseB_%s" % fill]
        r = OrderedDict()
        for k in ("2024_stub", "2025", "2026", "2025_2026", "all"):
            if k in a and k in b:
                r[k] = OrderedDict(net=rng(a[k]["net"], b[k]["net"]),
                                   cycles=[a[k]["cycles"], b[k]["cycles"]],
                                   won=[a[k]["won"], b[k]["won"]], lost=[a[k]["lost"], b[k]["lost"]],
                                   avg_net_premium_per_cycle=[a[k]["avg_net_premium_per_cycle"], b[k]["avg_net_premium_per_cycle"]],
                                   max_drawdown=[a[k]["max_drawdown"], b[k]["max_drawdown"]])
        ranges[fill] = r
    summary["ranges"] = ranges
    cols = ["phase", "fill_type", "sale_day", "wed", "sale_dow", "expiry", "days_to_exp", "strike", "spot", "spot_src",
            "otm", "bid", "ask", "fill", "premium", "close_day", "expiry_close", "intrinsic", "exit_bid", "exit_ask",
            "exit_px", "cost", "net", "status", "quote_note"]
    pd.DataFrame(allt)[cols].to_csv(os.path.join(OUT, "wed_biweekly8_trades.csv"), index=False, float_format="%.4f")
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)

    for name, s in summary.items():
        if name == "ranges":
            continue
        print("==", name, "notes", s["notes"], "quote_notes", s["quote_notes"])
        for k in ("2024_stub", "2025", "2026", "2025_2026", "all"):
            if k in s:
                r = s[k]
                print("  %-9s cyc %2d net %7d won %2d lost %2d avgPrem %6d avgBB %6d ITM %d open %d maxDD %6d (%s peak %s) streak %d" % (
                    k, r["cycles"], r["net"], r["won"], r["lost"], r["avg_net_premium_per_cycle"],
                    r["avg_buyback_cost_per_cycle"], r["itm"], r["open"], r["max_drawdown"], r["max_dd_at"],
                    r["max_dd_peak_at"], r["longest_losing_streak"]))
        print("  worst5:", s["all"]["worst5"])
    for fill in ("bid", "mid"):
        print("\nMonthly by sale month", fill, "(A | B)")
        ma = {r["sale_month"]: r for r in summary["phaseA_%s" % fill]["monthly"]}
        mb = {r["sale_month"]: r for r in summary["phaseB_%s" % fill]["monthly"]}
        for m in sorted(set(ma) | set(mb)):
            a = ma.get(m, {"cycles": 0, "pl": 0}); b = mb.get(m, {"cycles": 0, "pl": 0})
            print("  %s  A: %d cyc %7d   B: %d cyc %7d" % (m, a["cycles"], a["pl"], b["cycles"], b["pl"]))


if __name__ == "__main__":
    main()
