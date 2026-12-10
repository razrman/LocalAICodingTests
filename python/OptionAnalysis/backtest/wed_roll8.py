#!/usr/bin/env python3
"""John's "Wednesday to Wednesday" roll: every Wednesday at 10:00 ET sell 8 TSLA calls (of 1,000 shares) at the first listed
strike >= 104% of spot, expiring the Friday of the FOLLOWING week (~9 days out; same expiry choice as the existing
Wednesday 104% rule / biweekly_monday.py). The next Wednesday at 10:00 ET the batch is bought back at the ask (ITM or
OTM, ~2 days before expiry) and the new batch is sold. Only one batch is open at a time. Cash income only, no
reinvestment; the 8 calls are covered by 8 of the 10 lots of shares.

Holiday rule: Wednesday closed -> the next trading day. Expiry: first listed expiry in the following week (a Friday
unless the Friday is a holiday).
Quotes: 10:00 ET cbbo-1m cache reports/y2025/quotes_merged.csv (same loaders as biweekly_monday.py). If a needed quote is
missing/unusable at 10:00 the nearest snapshot the same day is used (09:45, then 10:30, then 15:55) and flagged in the
'quote_note' column. If none exists, intrinsic value from spot is used (flagged).
Fills: primary = sell at bid, buy back at ask. Sensitivity = sell and buy back at mid.
The last batch (sold Dec 9 2026) is marked to market at the Dec 9 2026 15:55 ask (mid in the mid run).
Fees: strategy_backtest.sell_net / buy_cost with qty 8.
P&L per batch = premium net of fees - buyback cost. Batches are grouped by SALE month. Drawdown is on cumulative P&L
ordered by buyback date.

  python3 backtest/wed_roll8.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import biweekly_monday as bm  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "reports", "wed_roll8")
QTY = 8
OTM = 1.04
LAST_DAY = None  # set from the data (Dec 9 2026)
FALLBACK = ("10:00", "09:45", "10:30", "15:55")


def sale_days(Q):
    days = set(Q.days)
    out, notes = [], []
    d = date(2024, 12, 11)  # first Wednesday in the data (data starts Tue Dec 10 2024)
    while d <= Q.days[-1]:
        sd = d
        while sd not in days and sd <= d + timedelta(days=4):
            sd += timedelta(days=1)
        if sd in days:
            out.append((d, sd))
            if sd != d:
                notes.append((str(d), "holiday -> sold %s" % sd))
        else:
            notes.append((str(d), "no sale day"))
        d += timedelta(days=7)
    return out, notes


def quote_at(Q, day, exp, k):
    """(bid, ask, snapshot) with fallback to the nearest snapshot the same day, or None."""
    for h in FALLBACK:
        qq = Q.get(day, h, exp, k)
        if qq and qq[0] >= 0 and qq[1] > 0 and qq[1] >= qq[0]:
            return qq[0], qq[1], h
    return None


def run(Q, spots, par, close, fill):
    sales, notes = sale_days(Q)
    last = Q.days[-1]
    batches = []
    for wed, sd in sales:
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
        batches.append(dict(fill_type=fill, wed=wed, sale_day=sd, expiry=exp, days_to_exp=(exp - sd).days, strike=k,
                            spot=round(spot, 4), spot_src=src, otm=round(k / spot - 1, 4), bid=b, ask=a, fill=px,
                            premium=sb.sell_net(px, QTY), buyback_day=None, bb_snapshot="", bb_bid=None, bb_ask=None,
                            bb_spot=None, bb_px=None, cost=0.0, status="", quote_note=""))
    # buy back each batch at the next batch's sale day (10:00)
    for i, t in enumerate(batches):
        if i + 1 < len(batches):
            bd = batches[i + 1]["sale_day"]
            assert bd <= t["expiry"], t
            qq = quote_at(Q, bd, t["expiry"], t["strike"])
            t["buyback_day"] = bd
            t["bb_spot"] = batches[i + 1]["spot"]
            if qq:
                t["bb_bid"], t["bb_ask"], t["bb_snapshot"] = qq
                if qq[2] != "10:00":
                    t["quote_note"] = "buyback quote from %s snapshot" % qq[2]
                ask, bid = qq[1], qq[0]
            else:
                intr = max(t["bb_spot"] - t["strike"], 0.0)
                ask = bid = intr
                t["bb_ask"], t["bb_bid"], t["bb_snapshot"] = ask, bid, "intrinsic"
                t["quote_note"] = "buyback quote missing all day; intrinsic used"
            t["status"] = "bought back"
        else:
            bd = last
            qq = Q.get(bd, "15:55", t["expiry"], t["strike"])
            t["buyback_day"] = bd
            t["bb_spot"] = None
            if qq and qq[1] > 0:
                t["bb_bid"], t["bb_ask"], t["bb_snapshot"] = qq[0], qq[1], "15:55"
                ask, bid = qq[1], qq[0]
            else:
                ask = bid = 0.0
                t["quote_note"] = "no 15:55 quote on last day"
            t["status"] = "open-mtm"
            t["quote_note"] = (t["quote_note"] + "; " if t["quote_note"] else "") + "marked at %s 15:55" % bd
        px = ask if fill == "bid" else round((ask + bid) / 2, 4)
        t["bb_px"] = px
        t["cost"] = sb.buy_cost(px, QTY) if px > 0 else 0.0
        t["net"] = t["premium"] - t["cost"]
        # expiry-day outcome for context (what hold-to-expiry would have done)
        ce = close.get(t["expiry"])
        t["expiry_close"] = ce
    return batches, notes


def stats(ts):
    nets = [t["net"] for t in ts]
    wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
    cum = peak = mdd = 0.0; mdd_at = None; peak_at = None; pk_at = "start"
    for t in sorted(ts, key=lambda t: t["buyback_day"]):
        cum += t["net"]
        if cum > peak:
            peak, pk_at = cum, t["buyback_day"]
        if peak - cum > mdd:
            mdd, mdd_at, peak_at = peak - cum, t["buyback_day"], pk_at
    worst5 = sorted(ts, key=lambda t: t["net"])[:5]
    streak = best = 0
    for t in sorted(ts, key=lambda t: t["sale_day"]):
        streak = streak + 1 if t["net"] <= 0 else 0
        best = max(best, streak)
    return OrderedDict(
        weeks=len(ts), net=round(sum(nets)), winning_weeks=len(wins), losing_weeks=len(losses),
        win_rate=round(len(wins) / len(ts), 3) if ts else 0,
        avg_win=round(np.mean(wins)) if wins else 0, avg_loss=round(np.mean(losses)) if losses else 0,
        avg_net_premium_per_week=round(np.mean([t["premium"] for t in ts])) if ts else 0,
        avg_buyback_cost_per_week=round(np.mean([t["cost"] for t in ts])) if ts else 0,
        worst5=[dict(sale_day=str(t["sale_day"]), buyback_day=str(t["buyback_day"]), strike=t["strike"], net=round(t["net"]))
                for t in worst5],
        max_drawdown=round(mdd), max_dd_at=str(mdd_at), max_dd_peak_at=str(peak_at), longest_losing_streak=best)


def monthly(ts):
    rows = []
    cum = 0.0
    for m in pd.period_range(min(t["sale_day"] for t in ts), max(t["sale_day"] for t in ts), freq="M"):
        x = [t for t in ts if pd.Period(t["sale_day"], "M") == m]
        prem = sum(t["premium"] for t in x); cost = sum(t["cost"] for t in x)
        cum += prem - cost
        rows.append(OrderedDict(sale_month=str(m), weeks=len(x), premium_net=round(prem), buyback_cost=round(cost),
                                pl=round(prem - cost), cumulative=round(cum), wins=sum(t["net"] > 0 for t in x),
                                losses=sum(t["net"] <= 0 for t in x)))
    return rows


def main():
    os.makedirs(OUT, exist_ok=True)
    Q, spots, par, close = bm.load()
    res, summary = {}, OrderedDict()
    for fill in ("bid", "mid"):
        ts, notes = run(Q, spots, par, close, fill)
        res[fill] = ts
        s = OrderedDict()
        for lab, f in (("2024_stub", lambda t: t["sale_day"].year == 2024), ("2025", lambda t: t["sale_day"].year == 2025),
                       ("2026", lambda t: t["sale_day"].year == 2026), ("2025_2026", lambda t: t["sale_day"].year >= 2025),
                       ("all", lambda t: True)):
            x = [t for t in ts if f(t)]
            if x:
                s[lab] = stats(x)
        s["notes"] = notes
        s["quote_notes"] = [(str(t["sale_day"]), t["quote_note"]) for t in ts if t["quote_note"]]
        s["monthly"] = monthly(ts)
        summary[fill] = s
    cols = ["sale_day", "wed", "expiry", "days_to_exp", "strike", "spot", "spot_src", "otm", "bid", "ask", "fill",
            "premium", "buyback_day", "bb_snapshot", "bb_bid", "bb_ask", "bb_spot", "bb_px", "cost", "net", "status",
            "expiry_close", "quote_note"]
    allt = pd.DataFrame(res["bid"] + res["mid"])
    allt[["fill_type"] + cols].to_csv(os.path.join(OUT, "wed_roll8_trades.csv"), index=False, float_format="%.4f")
    pd.DataFrame(summary["bid"]["monthly"]).to_csv(os.path.join(OUT, "monthly_pl.csv"), index=False)
    pd.DataFrame(summary["mid"]["monthly"]).to_csv(os.path.join(OUT, "monthly_pl_mid.csv"), index=False)
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)
    for fill in ("bid", "mid"):
        s = summary[fill]
        print("==", fill, "notes", s["notes"], "quote_notes", s["quote_notes"])
        for k in ("2024_stub", "2025", "2026", "2025_2026", "all"):
            if k in s:
                r = s[k]
                print("  %-9s weeks %3d net %7d win %3d lose %3d avgPrem %6d avgBB %6d maxDD %6d (%s peak %s) streak %d" % (
                    k, r["weeks"], r["net"], r["winning_weeks"], r["losing_weeks"], r["avg_net_premium_per_week"],
                    r["avg_buyback_cost_per_week"], r["max_drawdown"], r["max_dd_at"], r["max_dd_peak_at"], r["longest_losing_streak"]))
        print("  worst5 all:", s["all"]["worst5"])
        print("  avgWin/avgLoss", s["all"]["avg_win"], s["all"]["avg_loss"])
    print("\nMonthly (bid/ask), by sale month")
    mm = {r["sale_month"]: r for r in summary["mid"]["monthly"]}
    for r in summary["bid"]["monthly"]:
        print("  %s weeks %d prem %6d bb %6d PL %6d cum %7d | mid PL %6d" % (r["sale_month"], r["weeks"], r["premium_net"],
              r["buyback_cost"], r["pl"], r["cumulative"], mm[r["sale_month"]]["pl"]))


if __name__ == "__main__":
    main()
