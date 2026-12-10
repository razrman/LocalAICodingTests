#!/usr/bin/env python3
"""True out-of-sample test of the high-fear widen / skip rules on the prior year (sales Dec 10 2024 - Dec 9 2025).

The rules were chosen from the 2026 option year (Dec 10 2025 - Dec 9 2026); nothing is re-tuned on 2025.
Data: the newly bought Databento cbbo-1m files for Dec 10 2024 - Dec 9 2025 (reports/y2025/, built by build_2025_cache.py)
merged with the 2026 cache so trades sold in Dec 2025 settle on real quotes. Same engine as fear_widen_skip.py
(thursday_1000_hold.run via strike_distance_sweep.run_otm, assignment_account for account vs buy-and-hold).
F&G score: fg_indicator.build with Yahoo daily history since 2020 (no lookahead, as of the 10:00 ET sale moment).

  python3 backtest/fear_oos_2025.py
"""
import json, os, sys
from collections import OrderedDict
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import thursday_1000_hold as th  # noqa: E402
import assignment_account as aa  # noqa: E402
import strike_distance_sweep as sd  # noqa: E402
import fg_indicator as fg  # noqa: E402
import fear_widen_skip as fw  # noqa: E402

ROOT = os.path.dirname(HERE)
Y25 = (date(2024, 12, 10), date(2025, 12, 9))
Y26 = (date(2025, 12, 10), date(2026, 12, 9))
LEVELS = [1.03, 1.04, 1.05, 1.06, 1.07, 1.08, 1.10]


def merged_quotes():
    a = pd.read_csv(os.path.join(ROOT, "reports", "y2025", "quotes_1000et.csv"), dtype={"expiry": str})
    b = pd.read_csv(os.path.join(ROOT, "reports", "cbbo_10et", "quotes_1000et.csv"), dtype={"expiry": str})
    p = os.path.join(ROOT, "reports", "y2025", "quotes_merged.csv")
    pd.concat([a, b]).drop_duplicates(["day", "hhmm", "sym"]).to_csv(p, index=False)
    sa = pd.read_csv(os.path.join(ROOT, "reports", "y2025", "yahoo_hourly_spots.csv"))
    sb_ = pd.read_csv(os.path.join(ROOT, "reports", "cbbo_10et", "yahoo_hourly_spots.csv"))
    sp = os.path.join(ROOT, "reports", "y2025", "spots_merged.csv")
    pd.concat([sa.dropna(), sb_.dropna()]).drop_duplicates(["day", "hhmm"]).to_csv(sp, index=False)
    return p, sp


def main():
    qp, sp = merged_quotes()
    Q = th.Quotes(qp)
    spots = th.load_spots(sp)
    close = th.load_close(os.path.join(ROOT, "reports", "y2025", "tsla_daily_close.csv"))
    close.update(th.load_close(os.path.join(ROOT, "reports", "tsla_daily_close.csv")))
    opens, closes = aa.load_ohlc(os.path.join(ROOT, "reports", "y2025", "tsla_daily_ohlc.csv"))
    o26, c26 = aa.load_ohlc(os.path.join(ROOT, "reports", "tsla_daily_ohlc.csv"))
    opens.update(o26); closes.update(c26)
    fgs = fg.build(Q, os.path.join(ROOT, "reports", "fg", "yahoo_tsla_daily_long.json"), sp)
    fgs.to_csv(os.path.join(ROOT, "reports", "y2025", "fg_sale_days_2yr.csv"), index=False)
    windows = OrderedDict([("Y25", Y25), ("Y25_H1", (Y25[0], date(2025, 6, 7))), ("Y25_H2", (date(2025, 6, 8), Y25[1])), ("Y26", Y26)])
    avg_spot = {wn: sum(c for d, c in close.items() if w0 <= d <= w1) / max(1, len([1 for d in close if w0 <= d <= w1])) for wn, (w0, w1) in windows.items()}
    results = OrderedDict(); rows_out = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        g = fgs[fgs.sale_day_name == dname]
        sig = {r.sale_day: (r.fg, r.raw_ret5) for r in g.itertuples()}
        for fill in ("bid", "mid"):
            lt = {round(100 * o): sd.run_otm(Q, spots, close, wd, fill, o) for o in LEVELS}
            for rname, rule in fw.rules().items():
                recs = fw.build_trades(lt, {d: v for d, v in sig.items() if d in {t["sale_day"] for t in lt[104]}}, rule)
                name = "%s | %s | %s" % (dname, fill, rname)
                r = {wn: fw.window_stats(recs, w0, w1, avg_spot[wn]) for wn, (w0, w1) in windows.items()}
                traded = [t for t in recs if not t["skipped"]]
                rows, na = aa.account_series(traded, Q, opens, closes, "next_open", Q.days[0])
                r["account"] = {wn: aa.window_result(rows, w0, w1) for wn, (w0, w1) in (("Y25", Y25), ("Y26", Y26))}
                results[name] = r
                for t in recs:
                    rows_out.append(dict(variant=name, **t))
    out = os.path.join(ROOT, "reports", "y2025")
    pd.DataFrame(rows_out).to_csv(os.path.join(out, "oos_trades.csv"), index=False)
    json.dump(results, open(os.path.join(out, "oos_summary.json"), "w"), indent=1, default=str)
    for n, r in results.items():
        if "| bid |" not in n:
            continue
        s, t = r["Y25"], r["Y26"]
        print("%-55s Y25 net %7.0f %2d/%2d win %3.0f%% L/W %5s dd %6.0f | aff %2d sv %+6.0f gu %+6.0f | acct %+7.0f | Y26 net %7.0f" % (
            n, s["net"], s["weeks_traded"], s["weeks"], 100 * s["win_rate"], "%.2f" % s["loss_win_ratio"] if s["loss_win_ratio"] else "-",
            s["max_dd"], s["affected"], s["saved_in_losing"], s["given_up_in_winning"], r["account"]["Y25"]["diff"], t["net"]))


if __name__ == "__main__":
    main()
