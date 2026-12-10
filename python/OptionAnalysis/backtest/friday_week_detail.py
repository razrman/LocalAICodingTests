#!/usr/bin/env python3
"""Per-week detail for the Friday buyback study: option-only difference vs letting it expire (A), stock at the buyback time
(put-call parity) and at the close, and a split of the difference into ITM weeks and OTM weeks."""
import os, sys
from datetime import date
import pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backtest"))
import friday_buyback as fb
book = fb.load_friday()
w = pd.read_csv(os.path.join(ROOT, "reports", "friday", "friday_buyback_weeks.csv"))
rows = []
for sale in ("Wednesday", "Thursday"):
    for lvl in (104, 105):
        x = w[(w.sale == sale) & (w.level == lvl) & (w.fill == "bid")]
        a = x[x.method == "A"][["sale_day", "expiry", "strike", "close_exp", "itm", "opt"]].rename(columns={"opt": "optA"})
        for m in ["C 13:00", "C 14:00", "C 15:00", "C 15:30", "C 15:55", "D 13:00", "D 14:00", "D 15:00", "D 15:30", "D 15:55"]:
            y = x[x.method == m][["expiry", "opt", "bb_cost", "buyback"]].rename(columns={"opt": "optM"})
            z = a.merge(y, on="expiry")
            z["d"] = z.optM - z.optA
            z["spot_t"] = [fb.parity(book, date.fromisoformat(e), m.split()[1], date.fromisoformat(e), k) for e, k in zip(z.expiry, z.strike)]
            z["sale"] = sale; z["level"] = lvl; z["method"] = m
            rows.append(z)
d = pd.concat(rows)
d["year"] = d.sale_day.apply(lambda s: "2025" if s < "2025-12-10" else "2026")
d["move_to_close_pct"] = d.close_exp / d.spot_t - 1
d.to_csv(os.path.join(ROOT, "reports", "friday", "friday_week_detail.csv"), index=False)
for (sale, lvl), g in d.groupby(["sale", "level"]):
    if lvl != 104:
        continue
    for m in ["C 13:00", "C 15:30", "C 15:55", "D 15:30"]:
        print("=====", sale, lvl, m)
        for yn in ("2025", "2026"):
            z = g[(g.method == m) & (g.year == yn)]
            for lab, zz in (("ITM at close", z[z.itm]), ("OTM at close", z[~z.itm])):
                print("  %s %-13s weeks %2d  diff %+8.0f  better %2d worse %2d | stock move from buyback time to close: median %+.2f%%" % (
                    yn, lab, len(zz), zz.d.sum(), (zz.d > 0.5).sum(), (zz.d < -0.5).sum(), 100 * zz.move_to_close_pct.median()))
        z = g[g.method == m]
        print("  biggest losers / winners:")
        cols = ["sale_day", "expiry", "strike", "spot_t", "close_exp", "move_to_close_pct", "itm", "bb_cost", "d"]
        print(z.sort_values("d")[cols].head(4).to_string(index=False, float_format=lambda v: "%.3f" % v))
        print(z.sort_values("d")[cols].tail(3).to_string(index=False, float_format=lambda v: "%.3f" % v))
