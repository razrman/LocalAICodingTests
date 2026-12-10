#!/usr/bin/env python3
"""Assignment version of the Thursday / Wednesday 10:00 ET hold-to-expiry runs (thursday_1000_hold.py).

When a short call finishes ITM, the 5 x 100 shares behind it are CALLED AWAY at the strike on expiry day and bought back at
  (a) the next trading session's open (Monday 9:30 ET, Yahoo open), or
  (b) the expiry day's close (equivalent to an intrinsic buyback).
Start: 1,000 TSLA shares + $0 cash. Cash = premiums - option commissions/fees + assignment proceeds - rebuy cost.
Account value = shares held x TSLA close + cash - market value (15:55 ask) of short calls still open.
Buy-and-hold = 1,000 shares x TSLA close, no calls.
Assumptions: retirement account (no taxes), no share commissions, a fractional cash shortfall from rebuying is allowed,
share count returns to 1,000 after every rebuy.
"""
import csv, json, os, statistics, sys
from collections import OrderedDict
from datetime import date, timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402

SHARES = 1000
COVERED = 500          # 5 contracts


def load_ohlc(path):
    o, c = {}, {}
    for r in csv.DictReader(open(path)):
        d = date.fromisoformat(r["date"])
        o[d] = float(r["open"]); c[d] = float(r["close"])
    return o, c


def simulate(trades, Q, opens, closes, mode):
    """mode: 'next_open' or 'expiry_close'. Returns events and per-day account series."""
    days = sorted(closes)
    events = []   # (date, kind, cash_delta, share_delta)
    liability = {}  # day -> ask value of open short calls (for marking)
    n_assigned = 0
    for t in trades:
        events.append((t["sale_day"], "premium", t["premium"], 0))
        if t.get("bb"):
            events.append((t["bb_day"], "buyback", -t["cost"], 0))
        elif t["status"] == "ITM":
            e = t["expiry"]
            n_assigned += 1
            events.append((e, "assigned", t["strike"] * COVERED, -COVERED))
            if mode == "next_open":
                nxt = min(d for d in days if d > e)
                events.append((nxt, "rebuy", -opens[nxt] * COVERED, COVERED))
            else:
                events.append((e, "rebuy", -closes[e] * COVERED, COVERED))
    return events, n_assigned


def account_series(trades, Q, opens, closes, mode, start_day):
    events, n_assigned = simulate(trades, Q, opens, closes, mode)
    days = [d for d in sorted(closes) if start_day <= d <= Q.days[-1]]
    ev = {}
    for d, kind, cash, sh in events:
        ev.setdefault(d, []).append((kind, cash, sh))
    cash, shares = 0.0, SHARES
    rows = []
    # open short calls marked at 15:55 ask
    for d in days:
        # apply events of the day in order: premium, assignment, rebuy(expiry close) ; rebuy next open happens at open of its day
        for kind, dc, ds in ev.get(d, []):
            cash += dc
            shares += ds
        liab = 0.0
        for t in trades:
            end = t["bb_day"] if t.get("bb") else t["expiry"]
            if t["sale_day"] <= d < end:
                q = Q.get(d, "15:55", t["expiry"], t["strike"])
                liab += (q[1] if q and q[1] > 0 else 0.0) * COVERED
        px = closes[d]
        rows.append(dict(day=d, shares=shares, share_value=shares * px, cash=cash, short_call_liability=liab,
                         account=shares * px + cash - liab, buy_hold=SHARES * px, close=px))
    return rows, n_assigned


def window_result(rows, w0, w1):
    """Change in account value over the window: value at the last trading day <= w1 minus value at the last trading day < w0."""
    before = [r for r in rows if r["day"] < w0]
    inside = [r for r in rows if w0 <= r["day"] <= w1]
    base = before[-1] if before else dict(account=SHARES * inside[0]["close"], buy_hold=SHARES * inside[0]["close"])
    end = inside[-1]
    a0 = before[-1]["account"] if before else SHARES * inside[0]["close"]
    b0 = before[-1]["buy_hold"] if before else SHARES * inside[0]["close"]
    da, db = end["account"] - a0, end["buy_hold"] - b0
    # drawdown of account
    peak, mdd = -1e18, 0.0
    for r in inside:
        peak = max(peak, r["account"]); mdd = max(mdd, peak - r["account"])
    return dict(start_account=a0, end_account=end["account"], strategy_change=da, bh_change=db, diff=da - db,
                strat_pct=da / a0, bh_pct=db / b0, end_cash=end["cash"], end_shares=end["shares"], max_dd_account=mdd,
                start_day=str(before[-1]["day"]) if before else str(inside[0]["day"]), end_day=str(end["day"]))


def main():
    root = os.path.dirname(HERE)
    out = os.path.join(root, "reports")
    Q = th.Quotes(os.path.join(root, "reports", "cbbo_10et", "quotes_1000et.csv"))
    spots = th.load_spots(os.path.join(root, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    close = th.load_close(os.path.join(root, "reports", "tsla_daily_close.csv"))
    opens, closes = load_ohlc(os.path.join(root, "reports", "tsla_daily_ohlc.csv"))
    start = Q.days[0]
    A = (date(2026, 1, 7), date(2026, 10, 23))
    C = (Q.days[0], Q.days[-1])
    windows = OrderedDict([("A", A), ("C", C)])
    res = OrderedDict()
    weekly = OrderedDict()
    assign_log = []
    for wd, dname in ((3, "Thursday"), (2, "Wednesday")):
        for fill in ("bid", "mid"):
            trades = th.run(Q, spots, close, wd, fill)
            for mode in ("next_open", "expiry_close"):
                name = "%s 10:00 %s, rebuy %s" % (dname, fill, "next open" if mode == "next_open" else "expiry close")
                rows, na = account_series(trades, Q, opens, closes, mode, start)
                res[name] = {wn: window_result(rows, w0, w1) for wn, (w0, w1) in windows.items()}
                res[name]["assigned"] = na
                # weekly (last trading day of each week)
                wk = OrderedDict()
                for r in rows:
                    wk[sb.monday(r["day"])] = r
                weekly[name] = wk
                if fill == "bid":
                    for t in trades:
                        if t["status"] == "ITM":
                            e = t["expiry"]
                            nxt = min(d for d in sorted(closes) if d > e)
                            assign_log.append(dict(variant=dname, expiry=e, strike=t["strike"], close_exp=closes[e], next_day=nxt,
                                                   next_open=opens[nxt], gap_vs_close=opens[nxt] - closes[e],
                                                   rebuy_cost_diff_next_open_vs_close=(opens[nxt] - closes[e]) * COVERED))
    # print
    for n, r in res.items():
        print(n, "assigned:", r["assigned"])
        for wn in windows:
            s = r[wn]
            print("   %s (%s..%s): strategy %+9.0f (%+.2f%%)  buy&hold %+9.0f (%+.2f%%)  diff %+9.0f  end cash %+9.0f  maxDD %.0f" % (
                wn, s["start_day"], s["end_day"], s["strategy_change"], 100 * s["strat_pct"], s["bh_change"], 100 * s["bh_pct"], s["diff"],
                s["end_cash"], s["max_dd_account"]))
    # weekly csv
    weeks = sorted({w for wk in weekly.values() for w in wk})
    with open(os.path.join(out, "assignment_weekly_accounts.csv"), "w", newline="") as f:
        w = csv.writer(f)
        cols = ["week", "week_end_day", "close", "buy_hold"]
        for n in weekly:
            cols += [n + " | shares", n + " | share value", n + " | cash", n + " | account"]
        w.writerow(cols)
        for wk_ in weeks:
            any_ = next(weekly[n][wk_] for n in weekly if wk_ in weekly[n])
            row = [wk_.isoformat(), any_["day"].isoformat(), "%.2f" % any_["close"], "%.0f" % any_["buy_hold"]]
            for n in weekly:
                r = weekly[n].get(wk_)
                row += ["", "", "", ""] if r is None else [r["shares"], "%.0f" % r["share_value"], "%.0f" % r["cash"], "%.0f" % r["account"]]
            w.writerow(row)
    json.dump(dict(results=res, assignments=assign_log), open(os.path.join(out, "assignment_summary.json"), "w"), indent=1, default=str)
    print("ASSIGNMENTS (bid runs)")
    seen = set()
    for a in assign_log:
        k = (a["variant"], a["expiry"])
        if k in seen:
            continue
        seen.add(k)
        print("  %s exp %s K %g close %.2f  next %s open %.2f  gap %+.2f  cost diff %+.0f" % (
            a["variant"], a["expiry"], a["strike"], a["close_exp"], a["next_day"], a["next_open"], a["gap_vs_close"], a["rebuy_cost_diff_next_open_vs_close"]))


if __name__ == "__main__":
    main()
