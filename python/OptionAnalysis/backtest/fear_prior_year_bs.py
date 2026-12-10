#!/usr/bin/env python3
"""APPROXIMATE prior-year sanity check for the high-fear widen/skip rules (no option data before Dec 10 2025).

Black-Scholes approximation on Yahoo daily TSLA prices (free 5-year history, reports/fg/yahoo_tsla_daily_5y.json):
  sale moment = sale day's OPEN (proxy for 10:00 ET); strike = first 2.50-step strike >= level x spot;
  premium = BS call (r = 4%, vol = 20-day realized vol of closes before the sale day x k), minus the bid/mid haircut
  fitted on the option year; expiry = expiry day's CLOSE, ITM settled at intrinsic; 5 contracts; same fee model.
  k (vol multiplier) is fitted so the modelled 104% premiums match the actual 10:00 bid premiums in the option year.
F&G score: price-only version (no option components, weights renormalized), closes before the sale day + sale-day open.
Prior-year window P: sale days Dec 11 2024 to Dec 9 2025. Option year O: Dec 10 2025 to Dec 9 2026 (for comparison).

  python3 backtest/fear_prior_year_bs.py
"""
import json, math, os, sys
from collections import OrderedDict
from datetime import date, timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import option_analysis as oa  # noqa: E402
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import fg_indicator as fg  # noqa: E402
import fear_widen_skip as fw  # noqa: E402

QTY = 5
LEVELS = [104, 105, 106, 107, 108, 110]


def expiry_for(days, sale):
    mon = sb.monday(sale) + timedelta(days=7)
    wk = [d for d in days if mon <= d <= mon + timedelta(days=4)]
    return max(wk) if wk else None


def price_only_fg(daily, d, spot):
    score, comps, n = fg.fg_score(daily, d, spot, None)
    prior = list(daily[daily.date < d].close)
    closes = prior + [spot]
    ret5 = (spot / closes[-6] - 1) * 100 if len(closes) > 5 else 0.0
    rv = oa.realized_vol(prior)      # realized vol from completed days only
    return score, ret5, rv


def simulate(daily, wd, k, haircut, level):
    days = list(daily.date)
    idx = {d: i for i, d in enumerate(days)}
    out = []
    for d in th.sale_days(days, wd):
        e = expiry_for(days, d)
        if e is None or e <= d:
            continue
        spot = float(daily.open[idx[d]])
        score, ret5, rv = price_only_fg(daily, d, spot)
        if rv is None:
            continue
        K = math.ceil(level / 100 * spot / 2.5 - 1e-9) * 2.5
        now = pd.Timestamp(d)
        T = ((pd.Timestamp(e) - now).days + 6 / 24) / 365.0
        prem_mid = oa.bs_call(spot, K, T, 0.04, rv * k)
        px = max(prem_mid - haircut, 0.01)
        premium = sb.sell_net(px, QTY)
        ce = float(daily.close[idx[e]])
        intr = max(ce - K, 0.0)
        cost = sb.buy_cost(intr, QTY) if intr > 0 else 0.0
        out.append(dict(sale_day=d, expiry=e, spot=spot, strike=K, fg=score, ret5=ret5, rv=rv, px=px, premium=premium,
                        close_exp=ce, net=premium - cost, status="ITM" if intr > 0 else "expired", bb=False))
    return out


def fit_k(daily):
    """Fit vol multiplier and haircut to actual 10:00 premiums of the 104% strike in the option year."""
    t = pd.read_csv(os.path.join(ROOT, "reports", "strike_sweep_trades.csv"))
    t = t[t.variant.str.contains("104%")]
    t["sale_day"] = pd.to_datetime(t.sale_day).dt.date
    best = None
    for k in [x / 20 for x in range(10, 41)]:
        for hc in (0.0, 0.05, 0.10, 0.15, 0.20):
            err = []
            for wd, dn in ((2, "Wednesday"), (3, "Thursday")):
                sim = {s["sale_day"]: s for s in simulate(daily, wd, k, 0.0, 104)}
                a = t[(t.variant == f"{dn} 104% bid")]
                for r in a.itertuples():
                    if r.sale_day in sim:
                        err.append(sim[r.sale_day]["px"] - hc - r.bid)
            mae = sum(abs(x) for x in err) / len(err)
            bias = sum(err) / len(err)
            if best is None or mae < best[0]:
                best = (mae, k, hc, bias, len(err))
    return best


def main():
    daily = fg.yahoo_daily(os.path.join(ROOT, "reports", "fg", "yahoo_tsla_daily_5y.json"))
    mae, k, hc, bias, n = fit_k(daily)
    print("fit: k=%.2f haircut=%.2f MAE %.3f/share bias %+.3f on %d sale premiums" % (k, hc, mae, bias, n))
    P = (date(2024, 12, 11), date(2025, 12, 9))
    O = (date(2025, 12, 10), date(2026, 12, 9))
    # compare modelled vs actual weekly nets in option year
    act = pd.read_csv(os.path.join(ROOT, "reports", "strike_sweep_trades.csv"))
    act["sale_day"] = pd.to_datetime(act.sale_day).dt.date
    res = OrderedDict()
    for wd, dn in ((2, "Wednesday"), (3, "Thursday")):
        lt = {lv: simulate(daily, wd, k, hc, lv) for lv in LEVELS}
        for wn, (w0, w1) in (("P", P), ("O", O)):
            b = [x for x in lt[104] if w0 <= x["sale_day"] <= w1]
            a = act[(act.variant == f"{dn} 104% bid") & (act.sale_day >= w0) & (act.sale_day <= w1)]
            if len(a):
                m = pd.DataFrame(b)[["sale_day", "net"]].merge(a[["sale_day", "net"]], on="sale_day", suffixes=("_bs", "_act"))
                print("%s %s: BS-approx 104%% net %.0f (%d) vs actual-quote 104%% net %.0f (%d); weekly corr %.2f" % (
                    dn, wn, m.net_bs.sum(), len(m), m.net_act.sum(), len(m), m.net_bs.corr(m.net_act)))
        sig_rules = OrderedDict((nm, r) for nm, r in fw.rules().items())
        for rname, rule in sig_rules.items():
            base = {x["sale_day"]: x for x in lt[104]}
            recs = []
            for d in sorted(base):
                b = base[d]
                tgt = fw.decide(rule, b["fg"], b["ret5"])
                if tgt == fw.SKIP:
                    x = dict(b); x.update(net=0.0, premium=0.0, skipped=True, strike=None)
                else:
                    x = dict(next(y for y in lt[tgt] if y["sale_day"] == d)); x["skipped"] = False
                x["base_net"] = b["net"]; x["affected"] = x["skipped"] or x["strike"] != b["strike"]
                recs.append(x)
            r = {}
            for wn, (w0, w1) in (("P", P), ("O", O)):
                ins = [x for x in recs if w0 <= x["sale_day"] <= w1]
                tr = [x for x in ins if not x["skipped"]]
                nets = [x["net"] for x in tr]
                wins = [v for v in nets if v > 0]; losses = [v for v in nets if v <= 0]
                aff = [x for x in ins if x["affected"]]
                lose = [x for x in aff if x["base_net"] <= 0 or (not x["skipped"] and x["net"] <= 0)]
                win = [x for x in aff if x["base_net"] > 0 and (x["skipped"] or x["net"] > 0)]
                seq = sorted(tr, key=lambda x: x["expiry"])
                cum = peak = mdd = 0.0
                for x in seq:
                    cum += x["net"]; peak = max(peak, cum); mdd = max(mdd, peak - cum)
                r[wn] = dict(net=sum(nets), weeks=len(ins), traded=len(tr), win_rate=len(wins) / len(tr) if tr else 0,
                             avg_win=sum(wins) / len(wins) if wins else 0, avg_loss=sum(losses) / len(losses) if losses else 0,
                             max_dd=mdd, affected=len(aff), saved_in_losing=sum(x["net"] - x["base_net"] for x in lose),
                             given_up_in_winning=sum(x["net"] - x["base_net"] for x in win))
            res["%s | %s" % (dn, rname)] = r
    json.dump(dict(fit=dict(k=k, haircut=hc, mae=mae), results=res), open(os.path.join(ROOT, "reports", "fg", "fear_prior_year_bs.json"), "w"), indent=1, default=str)
    for n, r in res.items():
        print("%-58s | P %8.0f (%2d/%2d) dd %6.0f aff %2d sv %+7.0f gu %+7.0f | O %8.0f (%2d/%2d) dd %6.0f" % (
            n, r["P"]["net"], r["P"]["traded"], r["P"]["weeks"], r["P"]["max_dd"], r["P"]["affected"], r["P"]["saved_in_losing"],
            r["P"]["given_up_in_winning"], r["O"]["net"], r["O"]["traded"], r["O"]["weeks"], r["O"]["max_dd"]))


if __name__ == "__main__":
    main()
