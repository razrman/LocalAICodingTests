#!/usr/bin/env python3
"""Price-only check of John's hypothesis: "high-fear may presage a V recovery / return to mean."

For every weekly sale point (Wednesday and Thursday; previous trading day if a holiday), using Yahoo daily TSLA prices:
  sale spot   = the sale day's OPEN (proxy for 10:00 ET; for the option year the 10:00 spot is also available and compared)
  expiry      = last trading day of the NEXT week (the expiry the strategy sells), Friday or Thursday in a holiday week
  F&G score   = price-only momentum / fear-&-greed score (fg_indicator.fg_score without option components), closes before
                the sale day + sale spot
  5-day return = sale spot vs the close 5 trading days earlier
Outcomes from the sale spot to expiry: return at the expiry close; max run-up = highest daily HIGH from the sale day
through expiry vs sale spot; closed above 104% / 105% of the sale spot; touched 104% / 105% intraday.
Groups: high fear (F&G <= 40), 5-day drop <= -5%, and the other weeks. Periods: 2022-2024, 2025 (Dec 11 2024-Dec 9 2025),
2026 option year (Dec 10 2025-Dec 9 2026).
"""
import json, os, sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import strategy_backtest as sb  # noqa: E402
import thursday_1000_hold as th  # noqa: E402
import fg_indicator as fg  # noqa: E402
import fear_prior_year_bs as bs  # noqa: E402


def expiry_for(days, sale):
    return bs.expiry_for(days, sale)


def build():
    daily = fg.yahoo_daily(os.path.join(ROOT, "reports", "fg", "yahoo_tsla_daily_long.json"))
    days = list(daily.date)
    idx = {d: i for i, d in enumerate(days)}
    spots10 = th.load_spots(os.path.join(ROOT, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    rows = []
    for wd, dn in ((2, "Wednesday"), (3, "Thursday")):
        for d in th.sale_days(days, wd):
            if d < date(2022, 1, 3):
                continue
            e = expiry_for(days, d)
            if e is None or e <= d or e > days[-1]:
                continue
            if len(daily[daily.date < d]) < 260:
                continue
            spot = float(daily.open[idx[d]])
            score, ret5, rv = bs.price_only_fg(daily, d, spot)
            seg = daily[(daily.date >= d) & (daily.date <= e)]
            ce = float(daily.close[idx[e]])
            hi = float(seg.high.max())
            s10 = spots10.get((d, "10:00"))
            rows.append(dict(sale_day_name=dn, sale_day=d, expiry=e, spot_open=spot, spot_1000=s10, fg=score, ret5=ret5,
                             expiry_close=ce, ret_exp=ce / spot - 1, max_runup=hi / spot - 1,
                             above104=ce >= 1.04 * spot, above105=ce >= 1.05 * spot,
                             touch104=hi >= 1.04 * spot, touch105=hi >= 1.05 * spot))
    return pd.DataFrame(rows)


PERIODS = [("2022-2024", date(2022, 1, 3), date(2024, 12, 10)),
           ("2025 (Dec 11 2024-Dec 9 2025)", date(2024, 12, 11), date(2025, 12, 9)),
           ("2026 option year (Dec 10 2025-Dec 9 2026)", date(2025, 12, 10), date(2026, 12, 9))]


def grp_stats(g):
    if len(g) == 0:
        return None
    return dict(n=len(g), median_ret=g.ret_exp.median(), mean_ret=g.ret_exp.mean(), p10_ret=g.ret_exp.quantile(0.10),
                p90_ret=g.ret_exp.quantile(0.90), share_up=(g.ret_exp > 0).mean(),
                above104=g.above104.mean(), above105=g.above105.mean(), touch104=g.touch104.mean(),
                median_runup=g.max_runup.median(), p90_runup=g.max_runup.quantile(0.90))


def boot_diff(a, b, fn, n=4000, seed=7):
    rng = np.random.default_rng(seed)
    a = np.asarray(a, float); b = np.asarray(b, float)
    ds = []
    for _ in range(n):
        ds.append(fn(rng.choice(a, len(a))) - fn(rng.choice(b, len(b))))
    return np.percentile(ds, [5, 95])


def main():
    df = build()
    out = os.path.join(ROOT, "reports", "fg")
    df.to_csv(os.path.join(out, "fear_recovery_points.csv"), index=False)
    # spot proxy check in option year
    o = df[df.spot_1000.notna()]
    print("sale-open vs 10:00 spot, option year: median abs diff %.2f%%, max %.2f%%, n=%d" % (
        (o.spot_open / o.spot_1000 - 1).abs().median() * 100, (o.spot_open / o.spot_1000 - 1).abs().max() * 100, len(o)))
    res = {}
    for pname, p0, p1 in PERIODS:
        for dn in ("Wednesday", "Thursday", "both"):
            p = df[(df.sale_day >= p0) & (df.sale_day <= p1)]
            if dn != "both":
                p = p[p.sale_day_name == dn]
            groups = OrderedGroups = {
                "F&G<=40": p[p.fg <= 40], "F&G>40": p[p.fg > 40],
                "5d<=-5%": p[p.ret5 <= -5], "5d>-5%": p[p.ret5 > -5], "all": p}
            print("\n== %s | %s | weeks %d" % (pname, dn, len(p)))
            for gn, g in groups.items():
                s = grp_stats(g)
                if s is None:
                    continue
                print("  %-8s n=%3d med ret %+5.1f%% mean %+5.1f%% p10 %+5.1f%% p90 %+5.1f%% up %3.0f%% | close>104%% %3.0f%% >105%% %3.0f%% touch104 %3.0f%% | runup med %+5.1f%% p90 %+5.1f%%" % (
                    gn, s["n"], 100 * s["median_ret"], 100 * s["mean_ret"], 100 * s["p10_ret"], 100 * s["p90_ret"], 100 * s["share_up"],
                    100 * s["above104"], 100 * s["above105"], 100 * s["touch104"], 100 * s["median_runup"], 100 * s["p90_runup"]))
                res["%s | %s | %s" % (pname, dn, gn)] = s
            for a, b in (("F&G<=40", "F&G>40"), ("5d<=-5%", "5d>-5%")):
                ga, gb = groups[a], groups[b]
                if len(ga) > 3 and len(gb) > 3:
                    lo, hi = boot_diff(ga.ret_exp, gb.ret_exp, np.median)
                    lo2, hi2 = boot_diff(ga.above104.astype(float), gb.above104.astype(float), np.mean)
                    print("    %s minus %s: median ret diff 90%% CI [%+.1f%%, %+.1f%%]; close>104%% share diff 90%% CI [%+.0f%%, %+.0f%%]" % (
                        a, b, 100 * lo, 100 * hi, 100 * lo2, 100 * hi2))
    json.dump(res, open(os.path.join(out, "fear_recovery_summary.json"), "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
