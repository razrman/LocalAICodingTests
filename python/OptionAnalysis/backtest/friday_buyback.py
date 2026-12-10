#!/usr/bin/env python3
"""John: "What if I did a buyback of the option on Friday afternoon instead of just letting them expire."

Base: sell 5 calls at 104% (also 105%) at 10:00 ET each Wednesday (also Thursday), 1,000 shares, next-week expiry.
Uses the cached Databento cbbo-1m data for two years: 2025 (sales Dec 10 2024 - Dec 9 2025) and 2026 (Dec 10 2025 - Dec 9 2026).

Expiry-day handling:
  A  let it expire; ITM -> 500 shares called away at the strike, rebought at the next session's open (Monday open)
  B  same, but rebought at the expiry-day close
  C  buy back every call on expiry day at the ask (OTM and ITM), so no assignment; 13:00, 14:00, 15:00, 15:30, 15:55 ET
  D  buy back only if the stock is at/above the strike minus $1 at that time (ITM or within $1); otherwise let it expire (A)
Buyback asks: last cbbo-1m record at or before the time (reports/friday/quotes_friday.csv, built by build_friday_cache.py).
Stock price at the time: put-call parity from the same quotes (expiring contracts, strikes within 20%).
If the expiry day is a Thursday (Friday holiday) the buyback is on that Thursday.
"""
import json, os, sys
from collections import OrderedDict
from datetime import date, timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import assignment_account as aa  # noqa: E402
import strike_distance_sweep as sd  # noqa: E402
import fg_indicator as fg  # noqa: E402

ROOT = os.path.dirname(HERE)
Y25 = (date(2024, 12, 10), date(2025, 12, 9))
Y26 = (date(2025, 12, 10), date(2026, 12, 9))
TIMES = ["13:00", "14:00", "15:00", "15:30", "15:55"]
COVERED = 500


def load_friday():
    q = pd.read_csv(os.path.join(ROOT, "reports", "friday", "quotes_friday.csv"), dtype={"expiry": str})
    q["day"] = pd.to_datetime(q.day).dt.date
    q["exp"] = q.expiry.apply(th.exp_date)
    book = {}
    for d, h, e, r, k, b, a in zip(q.day, q.hhmm, q.exp, q.right, q.strike, q.bid_px_00, q.ask_px_00):
        book.setdefault((d, h), {})[(e, r, float(k))] = (b, a)
    return book


def parity(book, d, h, exp, ref):
    b = book.get((d, h), {})
    vals = []
    for k in sorted({k for (e, r, k) in b if e == exp}):
        c = b.get((exp, "C", k)); p = b.get((exp, "P", k))
        if c and p and not (pd.isna(c[0]) or pd.isna(c[1]) or pd.isna(p[0]) or pd.isna(p[1])) and c[0] > 0 and p[0] > 0:
            vals.append((k, (c[0] + c[1]) / 2 - (p[0] + p[1]) / 2 + k))
    vals = [v for v in vals if abs(v[0] / ref - 1) <= 0.2] or vals
    if not vals:
        return None
    s = sorted(v[1] for v in vals)[len(vals) // 2]
    near = sorted(vals, key=lambda v: abs(v[0] - s))[:3]
    return sorted(v[1] for v in near)[len(near) // 2]


def call_quote(book, d, h, exp, k):
    v = book.get((d, h), {}).get((exp, "C", float(k)))
    if v is None or pd.isna(v[1]):
        return None
    return (0.0 if pd.isna(v[0]) else float(v[0])), float(v[1])


def account(trades, opens, closes, days_all, mode, buyback, Q):
    """Account: start 1,000 shares + $0 cash. Each sale adds the premium. ITM calls that are not bought back are assigned
    (500 shares at the strike) and the shares rebought at the next session's open (mode next_open) or the expiry close (mode
    expiry_close). Bought-back calls pay the buyback cost on expiry day. Short calls still open are marked at the 15:55 ask."""
    events = []
    for t in trades:
        events.append((t["sale_day"], t["premium"], 0))
        if t["key"] in buyback:
            events.append((t["expiry"], -buyback[t["key"]], 0))
        elif t["itm"]:
            events.append((t["expiry"], t["strike"] * COVERED, -COVERED))
            if mode == "next_open":
                nxt = min(d for d in days_all if d > t["expiry"])
                events.append((nxt, -opens[nxt] * COVERED, COVERED))
            else:
                events.append((t["expiry"], -closes[t["expiry"]] * COVERED, COVERED))
    ev = {}
    for d, dc, ds in events:
        ev.setdefault(d, [0.0, 0])
        ev[d][0] += dc; ev[d][1] += ds
    cash, shares, rows = 0.0, 1000, []
    for d in days_all:
        if d in ev:
            cash += ev[d][0]; shares += ev[d][1]
        liab = 0.0
        for t in trades:
            if t["sale_day"] <= d < t["expiry"]:
                q = Q.get(d, "15:55", t["expiry"], t["strike"])
                liab += (q[1] if q and q[1] > 0 else 0.0) * COVERED
        rows.append(dict(day=d, account=shares * closes[d] + cash - liab, cash=cash, shares=shares))
    return rows


def main():
    Q = th.Quotes(os.path.join(ROOT, "reports", "y2025", "quotes_merged.csv"))
    spots = th.load_spots(os.path.join(ROOT, "reports", "y2025", "spots_merged.csv"))
    close = th.load_close(os.path.join(ROOT, "reports", "y2025", "tsla_daily_close.csv"))
    close.update(th.load_close(os.path.join(ROOT, "reports", "tsla_daily_close.csv")))
    opens, closes = aa.load_ohlc(os.path.join(ROOT, "reports", "y2025", "tsla_daily_ohlc.csv"))
    o26, c26 = aa.load_ohlc(os.path.join(ROOT, "reports", "tsla_daily_ohlc.csv"))
    opens.update(o26); closes.update(c26)
    book = load_friday()
    days_all = sorted(d for d in closes if d >= Q.days[0])
    years = OrderedDict([("2025", Y25), ("2026", Y26)])
    out = OrderedDict(); week_rows = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        for lvl in (1.04, 1.05):
            for fill in ("bid", "mid"):
                base = [t for t in sd.run_otm(Q, spots, close, wd, fill, lvl) if t["status"] in ("ITM", "expired")]
                for t in base:
                    t["key"] = (t["sale_day"], t["expiry"], t["strike"])
                    t["itm"] = close[t["expiry"]] > t["strike"]
                    t["intrinsic"] = max(close[t["expiry"]] - t["strike"], 0.0)
                    t["opt_A"] = t["premium"] - t["intrinsic"] * COVERED     # option-only, settled at intrinsic on the close
                # per-time quotes
                for t in base:
                    e = t["expiry"]
                    t["q"] = {}
                    for h in TIMES:
                        cq = call_quote(book, e, h, e, t["strike"])
                        sp = parity(book, e, h, e, t["strike"])
                        t["q"][h] = (cq, sp)
                methods = OrderedDict()
                methods["A"] = dict(bb={}, mode="next_open", opt={t["key"]: t["opt_A"] for t in base})
                methods["B"] = dict(bb={}, mode="expiry_close", opt={t["key"]: t["opt_A"] for t in base})
                for h in TIMES:
                    bbc, bbd = {}, {}
                    for t in base:
                        cq, sp = t["q"][h]
                        if cq is None or cq[1] <= 0:
                            continue
                        cost = sb.buy_cost(cq[1], 5)
                        bbc[t["key"]] = cost
                        if sp is not None and sp >= t["strike"] - 1.0:
                            bbd[t["key"]] = cost
                    for lab, bbd_ in (("C", bbc), ("D", bbd)):
                        opt = {}
                        for t in base:
                            if t["key"] in bbd_:
                                opt[t["key"]] = t["premium"] - bbd_[t["key"]]
                            else:
                                opt[t["key"]] = t["opt_A"]
                        methods["%s %s" % (lab, h)] = dict(bb=bbd_, mode="next_open", opt=opt)
                for mname, m in methods.items():
                    rows = account(base, opens, closes, days_all, m["mode"], m["bb"], Q)
                    for yn, (w0, w1) in years.items():
                        ts = [t for t in base if w0 <= t["sale_day"] <= w1]
                        opt = sum(m["opt"][t["key"]] for t in ts)
                        cum, peak, mdd = 0.0, 0.0, 0.0
                        for t in sorted(ts, key=lambda t: t["expiry"]):
                            cum += m["opt"][t["key"]]; peak = max(peak, cum); mdd = max(mdd, peak - cum)
                        inside = [r for r in rows if w0 <= r["day"] <= w1]
                        before = [r for r in rows if r["day"] < w0]
                        # baseline: prior close if the data has one, else the close of the first day of the window (as assignment_account)
                        b_acct = before[-1]["account"] if before else 1000 * closes[inside[0]["day"]]
                        b_close = closes[before[-1]["day"]] if before else closes[inside[0]["day"]]
                        acct = inside[-1]["account"] - b_acct
                        bh = 1000 * (closes[inside[-1]["day"]] - b_close)
                        peak, add = -1e18, 0.0
                        for r in inside:
                            peak = max(peak, r["account"]); add = max(add, peak - r["account"])
                        # penny buybacks: bought back calls that were OTM at the close
                        penny = sum(m["bb"][t["key"]] for t in ts if t["key"] in m["bb"] and not t["itm"])
                        nbb = sum(1 for t in ts if t["key"] in m["bb"])
                        npenny = sum(1 for t in ts if t["key"] in m["bb"] and not t["itm"])
                        better = worse = 0; bsum = wsum = 0.0
                        for t in ts:
                            d_ = m["opt"][t["key"]] - t["opt_A"]
                            if d_ > 0.5:
                                better += 1; bsum += d_
                            elif d_ < -0.5:
                                worse += 1; wsum += d_
                        out["%s %d%% %s | %s | %s" % (dname, round(100 * lvl), fill, mname, yn)] = dict(
                            trades=len(ts), opt=opt, acct=acct, bh=bh, acct_vs_bh=acct - bh, max_dd_opt=mdd, max_dd_acct=add,
                            n_buyback=nbb, n_penny=npenny, penny_cost=penny, weeks_better=better, weeks_worse=worse,
                            better_amt=bsum, worse_amt=wsum)
                    for t in base:
                        week_rows.append(dict(sale_day=t["sale_day"], sale=dname, level=round(100 * lvl), fill=fill, method=mname,
                                              expiry=t["expiry"], strike=t["strike"], close_exp=close[t["expiry"]], itm=t["itm"],
                                              premium=t["premium"], opt=m["opt"][t["key"]], opt_A=t["opt_A"],
                                              buyback=t["key"] in m["bb"], bb_cost=m["bb"].get(t["key"], 0.0)))
    o = os.path.join(ROOT, "reports", "friday")
    pd.DataFrame(week_rows).to_csv(os.path.join(o, "friday_buyback_weeks.csv"), index=False)
    json.dump(out, open(os.path.join(o, "friday_buyback_summary.json"), "w"), indent=1, default=str)
    for n, r in out.items():
        if " bid " not in n:
            continue
        print("%-45s trades %2d opt %8.0f acct-bh %+8.0f maxDD opt %7.0f acct %7.0f | bb %2d penny %2d cost %6.0f | better %2d %+7.0f worse %2d %+7.0f" % (
            n, r["trades"], r["opt"], r["acct_vs_bh"], r["max_dd_opt"], r["max_dd_acct"], r["n_buyback"], r["n_penny"], r["penny_cost"],
            r["weeks_better"], r["better_amt"], r["weeks_worse"], r["worse_amt"]))


if __name__ == "__main__":
    main()
