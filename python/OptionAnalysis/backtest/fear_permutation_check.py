#!/usr/bin/env python3
"""Is widening on LOW-FEAR weeks better than widening the same number of randomly chosen weeks?
Uses reports/y2025/oos_trades.csv (fear_oos_2025.py). One-sided permutation p-value, 20,000 shuffles, bid fills.
  python3 backtest/fear_permutation_check.py
"""
import os, json
import numpy as np, pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = pd.read_csv(os.path.join(ROOT, "reports", "y2025", "oos_trades.csv"))
rng = np.random.default_rng(7)
out = []
for wd in ("Wednesday", "Thursday"):
    base = T[T.variant == "%s | bid | fixed 104%%" % wd].set_index("sale_day")
    for lvl in (107, 110):
        w = T[T.variant == "%s | bid | fixed %d%%" % (wd, lvl)].set_index("sale_day")
        for lab, (a, b) in {"Y25": ("2024-12-10", "2025-12-09"), "Y26": ("2025-12-10", "2026-12-09")}.items():
            idx = [d for d in base.index if a <= d <= b]
            gain = (w.loc[idx, "net"] - base.loc[idx, "net"]).values
            f = base.loc[idx, "fg"].values
            for L in (30, 40, 45):
                m = f <= L
                n = int(m.sum())
                obs = gain[m].sum()
                sims = np.array([gain[rng.permutation(len(gain))[:n]].sum() for _ in range(20000)])
                out.append(dict(day=wd, level=lvl, window=lab, L=L, n=n, observed=float(obs), random_mean=float(sims.mean()), p=float((sims >= obs).mean())))
                print("%-9s widen to %d%% when F&G<=%d  %s n=%2d  gain %+8.0f  random-weeks mean %+8.0f  p=%.3f" % (wd, lvl, L, lab, n, obs, sims.mean(), (sims >= obs).mean()))
json.dump(out, open(os.path.join(ROOT, "reports", "y2025", "fear_permutation.json"), "w"), indent=1)
