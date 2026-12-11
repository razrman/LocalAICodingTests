#!/usr/bin/env python3
"""Weekly Wednesday 104% 5-contract covered calls (reports/y2025/oos_trades.csv "Wednesday | bid | fixed 104%") with a
ROLL FOR A CREDIT instead of the expiry-day buyback.

Baseline (rebuilt with the same engine as thursday_1000_hold.run and checked row by row against oos_trades.csv):
every Wednesday 10:00 ET (holiday -> previous trading day, as in that file) sell 5 calls at the bid, strike = first listed
strike >= 104% of spot (good_quote filter), expiring the Friday of the following week. ITM at the expiry close ->
bought back at the expiry-day 15:55 ask; else expires. Open at the end -> marked at the Dec 9 2026 15:55 ask.

Roll rule (this variant), tested on the expiry day D at the 15:55 ET snapshot, for every open position whose expiry
close is above its strike (same ITM test as the baseline):
  1. buy it back at the ask and, in the same snapshot, sell the same number of calls at the bid;
  2. expiry = the first listed expiry in the week after D (1 week later); strike = the HIGHEST listed strike >= the old
     strike with bid(new) - ask(old) >= 0 (any two-sided quote with bid > 0; strikes outside the cache are not available);
  3. if none, the 2-weeks-later expiry the same way (NOT AVAILABLE in the cache: the 15:55 snapshot only holds the
     expiring weekly and the next one, so this step never has data - logged as 'no 2wk expiry in cache');
  4. if neither works, close at the ask for the loss (as the baseline);
  5. a rolled position is tested again at its new expiry, no limit on the number of rolls;
  6. a chain = original sale + every roll + final expiry/close, counted as one result;
  7. coverage cap: at most 10 contracts open (10 lots of shares x 100). On a Wednesday sale day the number sold is
     min(5, 10 - open); if that is less than 5 the shortfall is skipped and logged with the premium given up;
  8. missing quotes: candidates are only the strikes actually quoted in the cache; if none qualifies the position is
     closed and logged;
  9. positions still open at the end are marked at the Dec 9 2026 15:55 ask.
Fills: primary = sell at bid / buy at ask (credit test = bid(new) - ask(old)). Mid sensitivity: everything at mid
(credit test = mid(new) - mid(old); baseline also sells/buys at mid).
Fees: strategy_backtest.sell_net / buy_cost (per leg).
Grouping: the main tables group a chain by the year/month of its FINAL expiry/close (this ties to the $29,399 / $43,249
baseline figures, which are grouped by expiry); a second table groups every cash flow (premium in, buybacks out) by the
month it happens. Drawdown: cumulative chain P&L ordered by the chain's end date.

  python3 backtest/wed_roll_credit.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import biweekly_monday as bm  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "reports", "wed_roll_credit")
QTY = 5
CAP = 10
OTM = 1.04


def px_of(b, a, fill):
    return b if fill == "bid" else round((a + b) / 2, 4)


def sale_pick(Q, spots, sd):
    """Baseline strike choice at the sale moment: (strike, bid, ask, exp, spot) or None (+ reason)."""
    spot = spots.get((sd, "10:00"))
    if spot is None:
        return None, "no spot"
    exps = [e for e in Q.expiries(sd, "10:00") if sb.monday(e) == sb.monday(sd) + timedelta(days=7)]
    if not exps:
        return None, "no following-week expiry"
    exp = exps[0]
    for k in Q.strikes(sd, "10:00", exp):
        if k >= OTM * spot:
            qq = Q.get(sd, "10:00", exp, k)
            if qq and sb.good_quote(*qq):
                return (k, qq[0], qq[1], exp, spot), ""
    return None, "no strike >= 104%"


def settle_leg(Q, close, last, exp, k, qty, fill):
    """Baseline settlement of a leg that is NOT rolled: returns (status, exit_px, cost, note)."""
    if exp in close and exp <= last:
        ce = close[exp]
        if ce > k:
            qq = Q.get(exp, "15:55", exp, k)
            if qq and qq[1] > 0:
                ask, bid = qq[1], qq[0]
                note = ""
            else:
                ask = bid = max(ce - k, 0.0); note = "expiry 15:55 quote missing, intrinsic used"
            e = px_of(bid, ask, "bid") if False else (ask if fill == "bid" else round((ask + bid) / 2, 4))
            return "ITM", e, sb.buy_cost(e, qty), note
        return "expired", 0.0, 0.0, ""
    qq = Q.get(last, "15:55", exp, k)
    if qq and qq[1] > 0:
        ask, bid = qq[1], qq[0]; note = ""
    else:
        ask = bid = 0.0; note = "no 15:55 quote on last day"
    e = ask if fill == "bid" else round((ask + bid) / 2, 4)
    return "open-mtm", e, sb.buy_cost(e, qty) if e > 0 else 0.0, note


def baseline(Q, spots, close, fill):
    last = Q.days[-1]
    rows = []
    for sd in th.sale_days(Q.days, 2):
        pick, why = sale_pick(Q, spots, sd)
        if not pick:
            continue
        k, b, a, exp, spot = pick
        px = px_of(b, a, fill)
        prem = sb.sell_net(px, QTY)
        status, e, cost, note = settle_leg(Q, close, last, exp, k, QTY, fill)
        rows.append(dict(sale_day=sd, expiry=exp, strike=k, bid=b, ask=a, premium=prem, exit_px=e, cost=cost,
                         net=prem - cost, status=status, end=exp, note=note))
    return rows


def find_roll(Q, D, k0, ask_old, bid_old, fill, spot_close):
    """Best roll at the 15:55 snapshot of day D. Returns (dict or None, reason)."""
    exps = Q.expiries(D, "15:55")
    mon = sb.monday(D)
    tried = []
    for wk, label in ((1, "1wk"), (2, "2wk")):
        es = [e for e in exps if sb.monday(e) == mon + timedelta(days=7 * wk)]
        if not es:
            tried.append("no %s expiry in cache" % label)
            continue
        e = es[0]
        old_px = ask_old if fill == "bid" else round((ask_old + bid_old) / 2, 4)
        best = None
        n_q = 0
        for k in Q.strikes(D, "15:55", e):
            if k < k0:
                continue
            qq = Q.get(D, "15:55", e, k)
            if not qq or not (qq[0] > 0 and qq[1] >= qq[0]):
                continue
            n_q += 1
            newpx = px_of(qq[0], qq[1], fill)
            if newpx - old_px >= 0:
                best = (k, qq[0], qq[1], newpx, newpx - old_px)   # strikes ascend: keep the highest qualifying
        if best:
            k, b, a, newpx, credit = best
            return dict(exp=e, strike=k, bid=b, ask=a, px=newpx, credit=credit, weeks=wk,
                        wide=not sb.good_quote(b, a)), ""
        tried.append("%s: no strike >= %g with credit >= 0 (%d quoted)" % (label, k0, n_q))
    return None, "; ".join(tried)


def run_roll(Q, spots, close, fill, base_by_day):
    last = Q.days[-1]
    sale_days = set(th.sale_days(Q.days, 2))
    chains, positions, skipped, events, cash = [], [], [], [], []
    cid = 0
    for d in Q.days:
        # ---- 10:00 sale
        if d in sale_days:
            pick, why = sale_pick(Q, spots, d)
            if pick:
                k, b, a, exp, spot = pick
                open_ct = sum(p["qty"] for p in positions)
                n = max(0, min(QTY, CAP - open_ct))
                if n < QTY:
                    bt = base_by_day.get(d)
                    skipped.append(dict(sale_day=d, would_sell=QTY, sold=n, open_contracts=open_ct, strike=k, bid=b,
                                        expiry=exp, premium_forgone=sb.sell_net(px_of(b, a, fill), QTY - n),
                                        baseline_net_of_that_trade=(bt["net"] * (QTY - n) / QTY) if bt else None))
                if n > 0:
                    px = px_of(b, a, fill)
                    prem = sb.sell_net(px, n)
                    cid += 1
                    ch = dict(chain=cid, sale_day=d, qty=n, strike0=k, expiry0=exp, bid0=b, premium0=prem, legs=[],
                              net=prem, rolls=0, status="open", end=None, notes=[])
                    chains.append(ch)
                    cash.append((d, prem, cid, "sale"))
                    positions.append(dict(chain=ch, qty=n, expiry=exp, strike=k))
        # ---- 15:55 expiries
        due = [p for p in positions if p["expiry"] == d]
        for p in sorted(due, key=lambda p: p["chain"]["chain"]):
            ch, k0, qty = p["chain"], p["strike"], p["qty"]
            ce = close.get(d)
            if ce is None or ce <= k0:
                positions.remove(p)
                ch.update(status="expired" if ch["rolls"] == 0 else "expired-after-roll", end=d)
                continue
            qo = Q.get(d, "15:55", d, k0)
            if qo and qo[1] > 0:
                bid_old, ask_old, note = qo[0], qo[1], ""
            else:
                bid_old = ask_old = max(ce - k0, 0.0); note = "old quote missing, intrinsic used"
            roll, reason = find_roll(Q, d, k0, ask_old, bid_old, fill, ce)
            old_px = ask_old if fill == "bid" else round((ask_old + bid_old) / 2, 4)
            cost = sb.buy_cost(old_px, qty)
            if roll is None:
                positions.remove(p)
                ch["net"] -= cost
                cash.append((d, -cost, ch["chain"], "close-loss"))
                ch.update(status="ITM-closed", end=d)
                if note: ch["notes"].append(note)
                ch["notes"].append("no roll at %s: %s" % (d, reason))
                continue
            newprem = sb.sell_net(roll["px"], qty)
            ch["net"] += newprem - cost
            ch["rolls"] += 1
            cash.append((d, -cost, ch["chain"], "roll-buyback"))
            cash.append((d, newprem, ch["chain"], "roll-sale"))
            ev = dict(chain=ch["chain"], roll_day=d, roll_no=ch["rolls"], old_strike=k0, old_ask=ask_old, spot_close=ce,
                      old_itm_pct=round(ce / k0 - 1, 4), new_expiry=roll["exp"], new_strike=roll["strike"],
                      new_bid=roll["bid"], new_ask=roll["ask"], credit_per_sh=round(roll["credit"], 4),
                      weeks=roll["weeks"], net_credit_after_fees=round(newprem - cost, 2),
                      still_itm=ce > roll["strike"], still_itm_pct=round(max(ce / roll["strike"] - 1, 0), 4),
                      intrinsic_exposure=round(max(ce - roll["strike"], 0) * qty * 100, 0), wide=roll["wide"])
            events.append(ev)
            if note: ch["notes"].append(note)
            p["expiry"], p["strike"] = roll["exp"], roll["strike"]
    # ---- end: mark open positions at the last day 15:55 ask
    for p in positions:
        ch = p["chain"]
        qq = Q.get(last, "15:55", p["expiry"], p["strike"])
        if qq and qq[1] > 0:
            bid, ask = qq
        else:
            bid = ask = 0.0; ch["notes"].append("no 15:55 quote on last day")
        e = ask if fill == "bid" else round((ask + bid) / 2, 4)
        cost = sb.buy_cost(e, p["qty"]) if e > 0 else 0.0
        ch["net"] -= cost
        cash.append((last, -cost, ch["chain"], "mark"))
        spot_last = close.get(last)
        ch.update(status="open-mtm", end=p["expiry"], mark_px=e, mark_spot=spot_last,
                  mark_itm_pct=round(max(spot_last / p["strike"] - 1, 0), 4) if spot_last else None,
                  strike_final=p["strike"])
    for ch in chains:
        ch["strike_final"] = ch.get("strike_final", None)
    return chains, skipped, events, cash


def stats(rows):
    nets = [r["net"] for r in rows]
    wins = [x for x in nets if x > 0]; losses = [x for x in nets if x <= 0]
    cum = peak = mdd = 0.0; mdd_at = mdd_peak = pk = "start"
    for r in sorted(rows, key=lambda r: (r["end"], r.get("chain", 0))):
        cum += r["net"]
        if cum > peak:
            peak, pk = cum, r["end"]
        if peak - cum > mdd:
            mdd, mdd_at, mdd_peak = peak - cum, r["end"], pk
    return OrderedDict(chains=len(rows), net=round(sum(nets)), won=len(wins), lost=len(losses),
                       avg_win=round(np.mean(wins)) if wins else 0, avg_loss=round(np.mean(losses)) if losses else 0,
                       worst=round(min(nets)) if nets else 0, max_drawdown=round(mdd), max_dd_at=str(mdd_at),
                       max_dd_peak_at=str(mdd_peak))


def by_year(rows):
    out = OrderedDict()
    for lab, f in (("2024", lambda r: r["end"].year == 2024), ("2025", lambda r: r["end"].year == 2025),
                   ("2026", lambda r: r["end"].year == 2026), ("2025_2026", lambda r: r["end"].year >= 2025),
                   ("all", lambda r: True)):
        x = [r for r in rows if f(r)]
        if x:
            out[lab] = stats(x)
    return out


def monthly_by_end(rows):
    s = {}
    for r in rows:
        m = str(pd.Period(r["end"], "M"))
        s.setdefault(m, [0, 0.0]); s[m][0] += 1; s[m][1] += r["net"]
    return {m: dict(chains=v[0], pl=round(v[1])) for m, v in sorted(s.items())}


def monthly_cash(cash):
    s = {}
    for d, amt, c, kind in cash:
        m = str(pd.Period(d, "M")); s[m] = s.get(m, 0.0) + amt
    return {m: round(v) for m, v in sorted(s.items())}


def base_cash(base):
    c = []
    for i, r in enumerate(base):
        c.append((r["sale_day"], r["premium"], i, "sale"))
        if r["cost"]:
            c.append((r["expiry"] if r["status"] != "open-mtm" else None, -r["cost"], i, "buyback"))
    return [(d if d else pd.Timestamp("2026-12-09").date(), a, i, k) for d, a, i, k in c]


def main():
    os.makedirs(OUT, exist_ok=True)
    Q, spots, par, close = bm.load()
    summary = OrderedDict()
    allrows, evrows, skiprows, chain_csv = [], [], [], []
    last = Q.days[-1]
    # ---- baseline check against oos_trades.csv
    ref = pd.read_csv(os.path.join(ROOT, "reports", "y2025", "oos_trades.csv"))
    ref = ref[ref.variant == "Wednesday | bid | fixed 104%"].copy()
    ref["sale_day"] = pd.to_datetime(ref.sale_day).dt.date
    for fill in ("bid", "mid"):
        base = baseline(Q, spots, close, fill)
        bd = {r["sale_day"]: r for r in base}
        for r in base:
            r["end"] = r["expiry"]
        chains, skipped, events, cash = run_roll(Q, spots, close, fill, bd)
        S = OrderedDict()
        if fill == "bid":
            m = ref.set_index("sale_day")
            diffs = [abs(bd[d]["net"] - m.loc[d, "net"]) for d in bd if d in m.index]
            S["baseline_check"] = dict(rows_mine=len(bd), rows_file=len(ref), matched_rows=len(diffs),
                                       max_abs_diff_per_row=round(max(diffs), 6),
                                       sum_diff=round(sum(bd[d]["net"] for d in bd) - ref.net.sum(), 6))
        S["baseline"] = by_year(base)
        S["roll"] = by_year(chains)
        S["baseline_monthly_by_end"] = monthly_by_end(base)
        S["roll_monthly_by_end"] = monthly_by_end(chains)
        S["baseline_monthly_cash"] = monthly_cash(base_cash(base))
        S["roll_monthly_cash"] = monthly_cash(cash)
        nr = len(events)
        S["roll_counts"] = dict(chains=len(chains), rolls=nr, chains_with_roll=sum(c["rolls"] > 0 for c in chains),
                                rolls_1wk=sum(e["weeks"] == 1 for e in events), rolls_2wk=sum(e["weeks"] == 2 for e in events),
                                max_rolls_in_chain=max(c["rolls"] for c in chains),
                                chains_ending_in_loss=sum(c["net"] < 0 for c in chains),
                                baseline_losing_trades=sum(r["net"] < 0 for r in base),
                                closed_without_roll=sum(c["status"] == "ITM-closed" for c in chains),
                                open_at_end=sum(c["status"] == "open-mtm" for c in chains),
                                wide_quote_rolls=sum(e["wide"] for e in events))
        for c in chains:
            c["weeks_long"] = round(((c["end"] - c["sale_day"]).days) / 7, 1)
        lc = max(chains, key=lambda c: (c["weeks_long"], c["rolls"]))
        S["longest_chain"] = dict(chain=lc["chain"], sale_day=str(lc["sale_day"]), end=str(lc["end"]), weeks=lc["weeks_long"],
                                  rolls=lc["rolls"], net=round(lc["net"]), status=lc["status"])
        mr = max(chains, key=lambda c: (c["rolls"], c["weeks_long"]))
        S["most_rolls_chain"] = dict(chain=mr["chain"], sale_day=str(mr["sale_day"]), end=str(mr["end"]), rolls=mr["rolls"],
                                     weeks=mr["weeks_long"], net=round(mr["net"]), status=mr["status"])
        S["worst_chains"] = [dict(chain=c["chain"], sale_day=str(c["sale_day"]), strike0=c["strike0"], end=str(c["end"]),
                                  rolls=c["rolls"], net=round(c["net"]), status=c["status"], notes=c["notes"][:2])
                             for c in sorted(chains, key=lambda c: c["net"])[:8]]
        S["worst_baseline"] = [dict(sale_day=str(r["sale_day"]), strike=r["strike"], net=round(r["net"]))
                               for r in sorted(base, key=lambda r: r["net"])[:8]]
        # named bad weeks
        def trace(sd):
            c = [c for c in chains if c["sale_day"] == __import__("datetime").date.fromisoformat(sd)]
            if not c:
                return None
            c = c[0]
            evs = [e for e in events if e["chain"] == c["chain"]]
            return dict(sale_day=sd, strike0=c["strike0"], expiry0=str(c["expiry0"]), premium0=round(c["premium0"]),
                        rolls=[dict(day=str(e["roll_day"]), old_k=e["old_strike"], old_ask=e["old_ask"], spot=e["spot_close"],
                                    new_exp=str(e["new_expiry"]), new_k=e["new_strike"], new_bid=e["new_bid"],
                                    net_credit=e["net_credit_after_fees"]) for e in evs],
                        end=str(c["end"]), status=c["status"], net=round(c["net"]), notes=c["notes"],
                        baseline_net=round(bd[c["sale_day"]]["net"]))
        S["trace_bad_weeks"] = {sd: trace(sd) for sd in ("2025-05-07", "2025-09-03", "2025-09-10", "2026-04-08", "2026-04-29",
                                                          "2026-11-25", "2025-03-19", "2025-04-16", "2025-04-23")}
        S["skipped"] = dict(n=len(skipped), premium_forgone=round(sum(s["premium_forgone"] for s in skipped)),
                            baseline_net_of_skipped=round(sum(s["baseline_net_of_that_trade"] or 0 for s in skipped)),
                            contracts=sum(s["would_sell"] - s["sold"] for s in skipped),
                            list=[dict(sale_day=str(s["sale_day"]), open=s["open_contracts"], sold=s["sold"],
                                       premium_forgone=round(s["premium_forgone"]),
                                       baseline_net=round(s["baseline_net_of_that_trade"]) if s["baseline_net_of_that_trade"] is not None else None)
                                  for s in skipped])
        itm = [e for e in events if e["still_itm"]]
        S["risk"] = dict(rolls_still_itm=len(itm),
                         max_still_itm_pct=max([e["still_itm_pct"] for e in itm], default=0),
                         max_intrinsic_exposure=max([e["intrinsic_exposure"] for e in itm], default=0),
                         max_old_itm_pct=max(e["old_itm_pct"] for e in events) if events else 0,
                         deep_itm_gt10pct_after_roll=[dict(chain=e["chain"], day=str(e["roll_day"]), spot=e["spot_close"],
                                                           new_k=e["new_strike"], pct=e["still_itm_pct"],
                                                           exposure=e["intrinsic_exposure"]) for e in itm if e["still_itm_pct"] > 0.10],
                         open_at_end=[dict(chain=c["chain"], strike=c["strike_final"], expiry=str(c["end"]),
                                           spot=c["mark_spot"], itm_pct=c["mark_itm_pct"], rolls=c["rolls"])
                                      for c in chains if c["status"] == "open-mtm"])
        S["roll_events"] = [OrderedDict((k, (str(v) if hasattr(v, "isoformat") else v)) for k, v in e.items()) for e in events]
        summary[fill] = S
        for c in chains:
            chain_csv.append(OrderedDict(fill_type=fill, chain=c["chain"], sale_day=c["sale_day"], qty=c["qty"],
                                         strike0=c["strike0"], expiry0=c["expiry0"], bid0=c["bid0"],
                                         premium0=round(c["premium0"], 2), rolls=c["rolls"], end=c["end"],
                                         weeks_long=c["weeks_long"], status=c["status"], net=round(c["net"], 2),
                                         baseline_net=round(bd[c["sale_day"]]["net"], 2) if c["sale_day"] in bd else None,
                                         notes=" | ".join(c["notes"])))
        for e in events:
            evrows.append(OrderedDict(fill_type=fill, **e))
        for s in skipped:
            skiprows.append(OrderedDict(fill_type=fill, **s))
    pd.DataFrame(chain_csv).to_csv(os.path.join(OUT, "chains.csv"), index=False)
    pd.DataFrame(evrows).to_csv(os.path.join(OUT, "rolls.csv"), index=False)
    pd.DataFrame(skiprows).to_csv(os.path.join(OUT, "skipped_wednesdays.csv"), index=False)
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)
    for fill in ("bid", "mid"):
        S = summary[fill]
        print("=====", fill)
        if "baseline_check" in S: print("baseline check", S["baseline_check"])
        for k in ("2024", "2025", "2026", "2025_2026", "all"):
            for nm in ("baseline", "roll"):
                if k in S[nm]:
                    r = S[nm][k]
                    print("  %-9s %-8s chains %3d net %7d won %3d lost %3d avgW %6d avgL %7d worst %7d maxDD %6d (%s peak %s)" % (
                        k, nm, r["chains"], r["net"], r["won"], r["lost"], r["avg_win"], r["avg_loss"], r["worst"],
                        r["max_drawdown"], r["max_dd_at"], r["max_dd_peak_at"]))
        for k in ("roll_counts", "longest_chain", "most_rolls_chain", "skipped", "risk"):
            v = S[k]
            if k == "skipped": v = {a: b for a, b in v.items() if a != "list"}
            print(" ", k, v)
        print("  worst chains:", S["worst_chains"][:5])
        print("  worst baseline:", S["worst_baseline"][:5])
    print("\nSkipped (bid):", summary["bid"]["skipped"]["list"])
    print("\nTraces (bid):")
    for sd, t in summary["bid"]["trace_bad_weeks"].items():
        print(" ", sd, t)


if __name__ == "__main__":
    main()
