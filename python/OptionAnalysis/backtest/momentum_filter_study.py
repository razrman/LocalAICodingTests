#!/usr/bin/env python3
"""Does a momentum filter explain which weeks John sells? Diagnose his skips and back-test "uptrend -> sit out" filters.

Uses strategy_backtest.py (same folder) and the cached cbbo-1m chains; Yahoo daily OHLC (cached) for the momentum signals.
Signals are measured at the Wednesday 10:30 ET sale point: closes through Tuesday plus the 10:30 snapshot spot.
Long-call trades in the history are never used for the sell/skip labels or the P&L comparison.

  python3 backtest/momentum_filter_study.py --data data/chains_databento --history history/trades_2026.tsv --out reports
"""
import argparse, csv, json, math, os, statistics, sys
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import strategy_backtest as sb  # noqa: E402


# ---------------------------------------------------------------- prices and signals
def load_ohlc(path, start="2025-09-01"):
    px = {}
    if os.path.exists(path):
        for r in csv.DictReader(open(path)):
            px[date.fromisoformat(r["date"])] = float(r["close"])
    last = max(px) if px else None
    if last is None or last < date.today() - timedelta(days=3):
        import urllib.request
        p1 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
        p2 = int(datetime.now(timezone.utc).timestamp()) + 86400
        url = "https://query1.finance.yahoo.com/v8/finance/chart/TSLA?period1=%d&period2=%d&interval=1d" % (p1, p2)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        j = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
        off = j["meta"].get("gmtoffset", -18000)
        for ts, c in zip(j["timestamp"], j["indicators"]["quote"][0]["close"]):
            if c is not None:
                px[datetime.fromtimestamp(ts + off, timezone.utc).date()] = float(c)
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "close"])
            for d in sorted(px):
                w.writerow([d.isoformat(), "%.2f" % px[d]])
    return px


def rsi(vals, n=14):
    d = np.diff(vals)
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    au, ad = up[:n].mean(), dn[:n].mean()
    for i in range(n, len(d)):
        au = (au * (n - 1) + up[i]) / n
        ad = (ad * (n - 1) + dn[i]) / n
    return 100.0 if ad == 0 else 100 - 100 / (1 + au / ad)


def signals(day, spot, px):
    """Momentum going into `day` at the 10:30 sale point. Returns dict of features (fractions, RSI in points)."""
    days = sorted(d for d in px if d < day)
    c = [px[d] for d in days]
    s = spot
    f = {}
    f["r3"] = s / c[-3] - 1
    f["r5"] = s / c[-5] - 1
    f["r10"] = s / c[-10] - 1
    f["pm10"] = s / statistics.mean(c[-10:]) - 1
    f["pm20"] = s / statistics.mean(c[-20:]) - 1
    f["rsi14"] = rsi(np.array(c[-60:] + [s]))
    mon = sb.monday(day)
    wk = defaultdict(list)
    for d in days:
        wk[sb.monday(d)].append(d)
    prev = sorted(m for m in wk if m < mon)
    f["prior_wk"] = px[wk[prev[-1]][-1]] / px[wk[prev[-2]][-1]] - 1
    f["wtd"] = s / px[wk[prev[-1]][-1]] - 1
    r = np.diff(np.log(np.array(c[-11:] + [s])))[-10:]
    f["rv10"] = float(r.std(ddof=1) * math.sqrt(252))
    return f


def forward(day, spot, px, expiry):
    """What TSLA did from the sale point to the following Friday expiry."""
    k = 1.05 * spot
    path = [px[d] for d in sorted(px) if day < d <= expiry]
    if not path:
        return {}
    return dict(fwd_ret=path[-1] / spot - 1, fwd_max=max(path) / spot - 1, hit_close=max(path) > k, itm_exp=path[-1] > k)


# ---------------------------------------------------------------- stats
def auc(x_skip, x_sold):
    """P(feature in a skipped week > feature in a sold week), ties half."""
    n = 0.0
    for a in x_skip:
        for b in x_sold:
            n += 1.0 if a > b else 0.5 if a == b else 0.0
    return n / (len(x_skip) * len(x_sold))


def best_stump(x, y):
    """Best single-threshold rule predicting skip (y=1). Direction chosen by the sign of the AUC. Returns (thr, dir, acc)."""
    best = (None, 1, 0.0)
    for t in sorted(set(x)):
        for dr in (1, -1):
            pred = [1 if dr * (xi - t) > 0 else 0 for xi in x]
            acc = sum(1 for p, yi in zip(pred, y) if p == yi) / len(y)
            if acc > best[2]:
                best = (t, dr, acc)
    return best


def loo_stump(x, y):
    ok = 0
    for i in range(len(x)):
        xs, ys = x[:i] + x[i + 1:], y[:i] + y[i + 1:]
        t, dr, _ = best_stump(xs, ys)
        ok += int((1 if dr * (x[i] - t) > 0 else 0) == y[i])
    return ok / len(x)


def logit_fit(X, y, l2=1.0, it=50):
    X1 = np.c_[np.ones(len(X)), X]
    w = np.zeros(X1.shape[1])
    R = l2 * np.eye(X1.shape[1]); R[0, 0] = 0
    for _ in range(it):
        p = 1 / (1 + np.exp(-X1 @ w))
        g = X1.T @ (p - y) + R @ w
        H = X1.T @ (X1 * (p * (1 - p))[:, None]) + R
        w = w - np.linalg.solve(H, g)
    return w


def logit_loo(X, y):
    ok = 0
    for i in range(len(y)):
        m = np.ones(len(y), bool); m[i] = False
        mu, sd = X[m].mean(0), X[m].std(0)
        w = logit_fit((X[m] - mu) / sd, y[m])
        p = 1 / (1 + math.exp(-(w[0] + ((X[i] - mu) / sd) @ w[1:])))
        ok += int((p > 0.5) == bool(y[i]))
    return ok / len(y)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/chains_databento")
    ap.add_argument("--history", default="history/trades_2026.tsv")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args()
    ch = sb.Chain(a.data)
    close, _ = sb.load_daily_close(ch, os.path.join(a.out, "tsla_daily_close.csv"))
    px = load_ohlc(os.path.join(a.out, "tsla_daily_close_ext.csv"))
    px.update({d: v for d, v in close.items()})
    trades = sb.load_actual(a.history)
    cyc = sb.actual_cycles(trades)               # covered (short) calls only
    by_week = defaultdict(list)
    for c in cyc:
        by_week[sb.monday(c["sale_date"])].append(c)
    weeks = sorted({sb.monday(d) for d in ch.days})
    wed = {}
    for d in ch.days:
        if d.weekday() == 2:
            wed[sb.monday(d)] = d
    wA0, wA1 = min(by_week), max(by_week)

    # features per week
    feats = OrderedDict()
    for w in weeks:
        d = wed.get(w)
        if d is None or "10:30" not in ch.snaps[d]:
            continue
        spot = ch.spot[(d, "10:30")]
        f = signals(d, spot, px)
        exp = sb.monday(d) + timedelta(days=11)
        while exp not in px and exp > d:
            exp -= timedelta(days=1)
        f.update(forward(d, spot, px, exp))
        f.update(week=w, wed=d, spot=spot, sold=int(w in by_week), in_window=int(wA0 <= w <= wA1))
        feats[w] = f
    names = ["r3", "r5", "r10", "pm10", "pm20", "rsi14", "prior_wk", "wtd", "rv10"]
    A = [f for f in feats.values() if f["in_window"]]
    y = [1 - f["sold"] for f in A]                # 1 = skipped
    n_sold, n_skip = sum(f["sold"] for f in A), sum(y)

    # --- (1) which signals separate sold from skipped weeks
    sig_rows = []
    for nm in names:
        xs = [f[nm] for f in A]
        sk = [f[nm] for f in A if not f["sold"]]
        so = [f[nm] for f in A if f["sold"]]
        t, dr, acc = best_stump(xs, y)
        sig_rows.append(dict(signal=nm, mean_sold=statistics.mean(so), mean_skipped=statistics.mean(sk),
                             median_sold=statistics.median(so), median_skipped=statistics.median(sk),
                             auc_skip_higher=auc(sk, so), stump_thr=t, stump_dir=">" if dr > 0 else "<",
                             stump_acc=acc, stump_loo_acc=loo_stump(xs, y)))
    base_rate = max(n_sold, n_skip) / len(A)
    X = np.array([[f["r5"], f["pm10"], f["rsi14"]] for f in A]); Y = np.array(y, float)
    mu, sd = X.mean(0), X.std(0)
    w3 = logit_fit((X - mu) / sd, Y)
    p3 = 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), (X - mu) / sd] @ w3)))
    logit = dict(features=["r5", "pm10", "rsi14"], coef_std=[float(v) for v in w3[1:]], in_sample_acc=float(((p3 > .5) == (Y > .5)).mean()),
                 loo_acc=logit_loo(X, Y), base_rate=base_rate)

    # forward outcome: skipped vs sold weeks
    def fwd(group):
        g = [f for f in group if "fwd_ret" in f]
        return dict(n=len(g), mean_fwd_ret=statistics.mean(f["fwd_ret"] for f in g), mean_fwd_max=statistics.mean(f["fwd_max"] for f in g),
                    hit_close=sum(f["hit_close"] for f in g), itm_exp=sum(f["itm_exp"] for f in g))
    fw = dict(skipped=fwd([f for f in A if not f["sold"]]), sold=fwd([f for f in A if f["sold"]]))

    # --- long calls (never used in labels / P&L)
    longs = defaultdict(list)
    for t in trades:
        if t["cat"] == "long":
            longs[t["symbol"]].append(t)
    long_rows = []
    for sym, ts in longs.items():
        o = [t for t in ts if t["kind"] == "long_open"]
        cl = [t for t in ts if t["kind"] == "long_close"]
        d0 = min(t["date"] for t in o)
        spot = ch.spot.get((d0, "10:30"))
        f = signals(d0, spot, px) if spot else {}
        mon = sb.monday(d0)
        long_rows.append(dict(symbol=sym, open=d0, close=max(t["date"] for t in cl) if cl else None, qty=sum(t["qty"] for t in o),
                              strike=o[0]["strike"], expiry=o[0]["exp"], open_px=o[0]["price"], pnl=sum(t["amount"] for t in ts),
                              spot=spot, r3=f.get("r3"), r5=f.get("r5"), r10=f.get("r10"), pm10=f.get("pm10"), rsi14=f.get("rsi14"),
                              prior_wk=f.get("prior_wk"), week=mon, covered_sold_that_week=int(mon in by_week)))
    long_rows.sort(key=lambda r: r["open"])

    # --- (2) filters
    FILTERS = OrderedDict()
    for x in (0, 2, 3, 5, 8):
        FILTERS["skip if 5d return > %d%%" % x] = (lambda f, x=x: f["r5"] > x / 100)
    for x in (3, 5):
        FILTERS["skip if 3d return > %d%%" % x] = (lambda f, x=x: f["r3"] > x / 100)
    for x in (3, 5, 10):
        FILTERS["skip if 10d return > %d%%" % x] = (lambda f, x=x: f["r10"] > x / 100)
    for r in (50, 55, 60, 65, 70):
        FILTERS["skip if above 10d MA and RSI > %d" % r] = (lambda f, r=r: f["pm10"] > 0 and f["rsi14"] > r)
    FILTERS["skip if above 20d MA"] = lambda f: f["pm20"] > 0
    for z in (0, 3, 5, 8):
        FILTERS["skip if prior week > +%d%%" % z] = (lambda f, z=z: f["prior_wk"] > z / 100)

    POST = OrderedDict([   # added after seeing his skips follow drops as often as rallies: post-hoc, not part of the fit/test pool
        ("post-hoc: skip if 5d return < -5%", lambda f: f["r5"] < -0.05),
        ("post-hoc: skip if 5d return < -3%", lambda f: f["r5"] < -0.03),
        ("post-hoc: skip if 5d return < -4%", lambda f: f["r5"] < -0.04),
        ("post-hoc: skip if 5d return < -6%", lambda f: f["r5"] < -0.06),
        ("post-hoc: skip if 5d return < -8%", lambda f: f["r5"] < -0.08),
        ("post-hoc: skip if RSI < 40", lambda f: f["rsi14"] < 40),
        ("post-hoc: skip if |5d return| > 5%", lambda f: abs(f["r5"]) > 0.05),
    ])
    pool = list(FILTERS)
    FILTERS.update(POST)
    feat_by_day = {f["wed"]: f for f in feats.values()}
    qty_week = {w: int(statistics.median([c["qty"] for c in cs])) for w, cs in by_week.items()}
    typical = int(statistics.median([c["qty"] for c in cyc]))
    qfw = lambda mon: qty_week.get(mon, typical)  # noqa
    BASES = OrderedDict([("stop+roll", dict(stop="strike", roll=True)), ("hold-only", dict(stop=None, roll=False))])
    wA = (wA0, wA1)
    wC = (weeks[0], weeks[-1])
    w26 = (date(2026, 1, 5), weeks[-1])
    H1 = (date(2026, 1, 5), date(2026, 6, 29))
    H2 = (date(2026, 7, 6), weeks[-1])

    def run(base, flt):
        sk = (lambda d: bool(flt(feat_by_day[d]))) if flt else None
        return sb.run_strategy(ch, close, wd=2, fill="bid", qty_for_week=qfw, skip=sk, **BASES[base])[0]

    def pl(tr, w):
        s = [t for t in tr if w[0] <= t["week"] <= w[1]]
        return sum(sb.net_of(t) for t in s), len(s)

    rows, runs = [], {}
    for base in BASES:
        for nm in [None] + list(FILTERS):
            flt = FILTERS[nm] if nm else None
            tr = run(base, flt)
            runs[(base, nm)] = tr
            sk_weeks = {w for w, f in feats.items() if flt and flt(f)}
            ofA = [f for f in A]
            match = sum(1 for f in ofA if (f["week"] not in sk_weeks) == bool(f["sold"])) if flt else sum(1 for f in ofA if f["sold"])
            kept_sold = sum(1 for f in ofA if f["sold"] and f["week"] not in sk_weeks)
            skipped_skip = sum(1 for f in ofA if (not f["sold"]) and f["week"] in sk_weeks)
            nA, tA = pl(tr, wA)[0], pl(tr, wA)[1]
            nC, tC = pl(tr, wC)
            n26, t26 = pl(tr, w26)
            rows.append(dict(base=base, filter=nm or "none (baseline)", net_A=nA, trades_A=tA, net_2026=n26, net_year=nC, trades_year=tC,
                             weeks_filtered_A=sum(1 for f in ofA if f["week"] in sk_weeks), match_A=match, match_pct_A=match / len(ofA),
                             his_sold_kept=kept_sold, his_skips_caught=skipped_skip, h1=pl(tr, H1)[0], h2=pl(tr, H2)[0]))
    # --- H1 / H2 fit-and-test (choose the filter with the best P&L on one half, test on the other)
    cv = []
    for base in BASES:
        cand = [r for r in rows if r["base"] == base and r["filter"] in pool]
        b = [r for r in rows if r["base"] == base and r["filter"] == "none (baseline)"][0]
        for fit, test, lf, lt in (("H1", "H2", "h1", "h2"), ("H2", "H1", "h2", "h1")):
            best = max(cand, key=lambda r: r[lf])
            cv.append(dict(base=base, fit_on=fit, chosen=best["filter"], in_sample=best[lf], in_sample_baseline=b[lf],
                           out_of_sample=best[lt], out_of_sample_baseline=b[lt]))
    # --- his own sell/skip, shown as the reference
    his_note = dict(window=[sb.d2s(wA0), sb.d2s(wA1)], weeks=len(A), sold=n_sold, skipped=n_skip, actual_net=sum(c["net"] for c in cyc),
                    long_calls_excluded_pnl=sum(r["pnl"] for r in long_rows))

    # --- write
    out = a.out
    def wcsv(name, rs):
        with open(os.path.join(out, name), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0].keys()))
            w.writeheader()
            for r in rs:
                w.writerow({k: (v.isoformat() if isinstance(v, date) else "%.4f" % v if isinstance(v, float) else v) for k, v in r.items()})
    wcsv("momentum_features.csv", [{k: v for k, v in f.items()} for f in feats.values()])
    wcsv("momentum_signal_stats.csv", sig_rows)
    wcsv("momentum_filters.csv", rows)
    wcsv("momentum_h1h2.csv", cv)
    wcsv("long_call_trades.csv", long_rows)
    json.dump(dict(signals=sig_rows, logit=logit, forward=fw, his=his_note, base_rate=base_rate, cv=cv), open(os.path.join(out, "momentum_summary.json"), "w"),
              indent=1, default=str)
    L = ["# Momentum filter study (generated by backtest/momentum_filter_study.py)\n",
         "Weeks %s to %s: %d weeks, he sold %d and skipped %d (majority-class accuracy %.0f%%). Long calls excluded from labels and P&L.\n" % (
             sb.d2s(wA0), sb.d2s(wA1), len(A), n_sold, n_skip, 100 * base_rate),
         "## Signals at the Wednesday 10:30 sale point\n", "| Signal | mean sold | mean skipped | AUC (skip higher) | best single threshold | accuracy | leave-one-out |", "|---|---|---|---|---|---|---|"]
    for r in sig_rows:
        L.append("| %s | %.3f | %.3f | %.2f | %s %.3f | %.0f%% | %.0f%% |" % (r["signal"], r["mean_sold"], r["mean_skipped"], r["auc_skip_higher"],
                 r["stump_dir"], r["stump_thr"], 100 * r["stump_acc"], 100 * r["stump_loo_acc"]))
    L += ["", "Logistic (r5, price vs 10d MA, RSI14, standardized, L2): in-sample accuracy %.0f%%, leave-one-out %.0f%%." % (100 * logit["in_sample_acc"], 100 * logit["loo_acc"]),
          "", "## Filters (net $, weeks traded)\n", "| Base | Filter | Jan 7-Oct 23 | Year | Weeks filtered | Match with his sell/skip | H1 | H2 |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %.0f (%d) | %.0f (%d) | %d | %d/%d | %.0f | %.0f |" % (r["base"], r["filter"], r["net_A"], r["trades_A"], r["net_year"], r["trades_year"],
                 r["weeks_filtered_A"], r["match_A"], len(A), r["h1"], r["h2"]))
    L += ["", "## Fit on one half, test on the other (uptrend filters only)\n", "| Base | Fit on | Chosen | In-sample | Baseline same half | Out-of-sample | Baseline other half |", "|---|---|---|---|---|---|---|"]
    for c in cv:
        L.append("| %s | %s | %s | %.0f | %.0f | %.0f | %.0f |" % (c["base"], c["fit_on"], c["chosen"], c["in_sample"], c["in_sample_baseline"], c["out_of_sample"], c["out_of_sample_baseline"]))
    L += ["", "## Long calls (excluded)\n", "| Opened | Contracts | Contract | P&L | r3 | r5 | r10 | RSI |", "|---|---|---|---|---|---|---|---|"]
    for r in long_rows:
        L.append("| %s | %d | %s | %.0f | %.1f%% | %.1f%% | %.1f%% | %.0f |" % (r["open"], r["qty"], r["symbol"], r["pnl"], 100 * (r["r3"] or 0), 100 * (r["r5"] or 0), 100 * (r["r10"] or 0), r["rsi14"] or 0))
    open(os.path.join(out, "momentum_summary.md"), "w").write("\n".join(L) + "\n")
    print("weeks in window A: %d sold %d skipped %d (majority-class accuracy %.0f%%)" % (len(A), n_sold, n_skip, 100 * base_rate))
    for r in sig_rows:
        print("%-9s sold %7.3f skip %7.3f  AUC %.2f  stump %s%.3f acc %.0f%% (LOO %.0f%%)" % (
            r["signal"], r["mean_sold"], r["mean_skipped"], r["auc_skip_higher"], r["stump_dir"], r["stump_thr"], 100 * r["stump_acc"], 100 * r["stump_loo_acc"]))
    print("logit", logit)
    print("forward", fw)
    for r in long_rows:
        print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
    print(his_note)
    for r in rows:
        print("%-9s %-38s A %8.0f (%2d) 2026 %8.0f yr %8.0f (%2d) filt %2d match %2d/%d kept %2d/%d skips %2d/%d | H1 %7.0f H2 %7.0f" % (
            r["base"], r["filter"], r["net_A"], r["trades_A"], r["net_2026"], r["net_year"], r["trades_year"], r["weeks_filtered_A"], r["match_A"], len(A),
            r["his_sold_kept"], n_sold, r["his_skips_caught"], n_skip, r["h1"], r["h2"]))
    for c in cv:
        print(c)


if __name__ == "__main__":
    main()
