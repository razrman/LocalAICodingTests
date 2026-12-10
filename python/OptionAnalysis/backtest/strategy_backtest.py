#!/usr/bin/env python3
"""Week-by-week back-test of the weekly covered-call strategy, compared with actual trades.

Strategy (see README / option_analysis.py): each week sell the NEXT week's Friday call, strike = first listed
strike >= 1.05 x spot (quote must pass the README quality test: bid>0 and spread <=15% or <=$0.10).
  * sale on Wednesday ~10:30 ET (variant: Thursday)
  * early roll: on the sale weekday of the open call's expiry week, if the call mid < $0.50, buy it at the ask and
    sell the next week's call
  * stop: at 15:55 ET, if the call ask >= 180% of the sale price AND spot > strike (README breakeven variant:
    spot > strike + sale price), buy it back at the ask
  * otherwise hold to expiry; ITM at expiry => bought back at the 15:55 ask (shares are kept)
Inputs: cached cbbo-1m snapshot CSVs from collector/databento_probe.py (data/chains_databento/<date>/TSLA.csv)
and, optionally, the broker history TSV (kept out of git) for the comparison.
No network use except an optional Yahoo daily-close fetch (falls back to the CSV 15:55 spot).

  python3 backtest/strategy_backtest.py --data data/chains_databento --history history/trades_2026.tsv --out reports
Requires pandas (the project .venv).
"""
import argparse, csv, glob, json, os, re, statistics, sys
from collections import defaultdict, OrderedDict
from datetime import date, datetime, timedelta, timezone

import pandas as pd

OTM = 1.05
ROLL_BELOW = 0.50
STOP_MULT = 1.8
COMM = 0.65            # $/contract, sell-to-open; buy-to-close only when price >= BUY_COMM_MIN (history: free <= $0.39)
BUY_COMM_MIN = 0.50
DEFAULT_QTY = 5
CLOSE_SNAP = "15:55"


# ---------------------------------------------------------------- helpers
def fee_sell(gross, qty):
    return 0.0000278 * gross + 0.0115 * qty


def fee_buy(qty):
    return 0.014 * qty


def sell_net(px, qty):
    g = px * qty * 100
    return g - COMM * qty - fee_sell(g, qty)


def buy_cost(px, qty):
    g = px * qty * 100
    return g + (COMM * qty if px >= BUY_COMM_MIN else 0.0) + fee_buy(qty)


def monday(d):
    return d - timedelta(days=d.weekday())


def d2s(d):
    return d.isoformat() if d else ""


# ---------------------------------------------------------------- chain data
class Chain:
    def __init__(self, data_dir):
        self.q = {}        # (day, hhmm) -> {(expiry, strike): (bid, ask)}
        self.spot = {}     # (day, hhmm) -> spot
        self.snaps = defaultdict(list)
        files = sorted(glob.glob(os.path.join(data_dir, "*", "TSLA.csv")))
        if not files:
            sys.exit("no TSLA.csv files under %s" % data_dir)
        for f in files:
            df = pd.read_csv(f, usecols=["snapshot_et", "spot", "expiry", "right", "strike", "bid", "ask"])
            df = df[df["right"] == "C"]
            df["day"] = df["snapshot_et"].str.slice(0, 10)
            df["hhmm"] = df["snapshot_et"].str.slice(11, 16)
            for (day, hhmm), g in df.groupby(["day", "hhmm"]):
                d = date.fromisoformat(day)
                key = (d, hhmm)
                self.q[key] = {(date.fromisoformat(e), float(k)): (b, a) for e, k, b, a in
                               zip(g["expiry"], g["strike"], g["bid"], g["ask"])}
                self.spot[key] = float(g["spot"].iloc[0])
                self.snaps[d].append(hhmm)
        for d in self.snaps:
            self.snaps[d].sort()
        self.days = sorted(self.snaps)

    def close_snap(self, d):
        s = self.snaps[d]
        return CLOSE_SNAP if CLOSE_SNAP in s else s[-1]

    def quote(self, d, hhmm, exp, strike):
        r = self.q.get((d, hhmm), {}).get((exp, float(strike)))
        if not r:
            return None
        b, a = r
        if pd.isna(b) or pd.isna(a):
            return None
        return float(b), float(a)

    def expiries(self, d, hhmm):
        return sorted({e for (e, k) in self.q.get((d, hhmm), {})})

    def strikes(self, d, hhmm, exp):
        return sorted(k for (e, k) in self.q.get((d, hhmm), {}) if e == exp)


def good_quote(b, a):
    if not (b > 0 and a > 0 and a >= b):
        return False
    mid = (a + b) / 2
    return (a - b) / mid <= 0.15 or (a - b) <= 0.10


def load_daily_close(chain, cache_path):
    """Official daily closes (Yahoo chart API, cached); falls back to the 15:55 snapshot spot."""
    px = {}
    if os.path.exists(cache_path):
        for r in csv.DictReader(open(cache_path)):
            px[date.fromisoformat(r["date"])] = float(r["close"])
    missing = [d for d in chain.days if d not in px]
    if missing:
        try:
            import urllib.request
            p1 = int(datetime(missing[0].year, missing[0].month, missing[0].day).timestamp()) - 86400 * 3
            p2 = int(datetime.now().timestamp()) + 86400
            url = ("https://query1.finance.yahoo.com/v8/finance/chart/TSLA?period1=%d&period2=%d&interval=1d" % (p1, p2))
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            j = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
            for ts, c in zip(j["timestamp"], j["indicators"]["quote"][0]["close"]):
                if c is not None:
                    px[datetime.fromtimestamp(ts + j["meta"].get("gmtoffset", -18000), timezone.utc).date()] = float(c)
            with open(cache_path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["date", "close"])
                for d in sorted(px):
                    w.writerow([d.isoformat(), "%.2f" % px[d]])
        except Exception as e:  # noqa
            print("Yahoo daily fetch failed (%s); using snapshot spots" % e)
    out = {}
    for d in chain.days:
        out[d] = px.get(d, chain.spot[(d, chain.close_snap(d))])
    return out, sum(1 for d in chain.days if d not in px)


# ---------------------------------------------------------------- actual trades
def money(s):
    s = (s or "").strip().replace("$", "").replace(",", "")
    return float(s) if s else 0.0


def load_actual(path):
    rows = list(csv.reader(open(path, encoding="utf-8-sig", newline=""), delimiter="\t"))
    tr = []
    for idx, r in enumerate(rows):
        if len(r) < 9 or not re.match(r"\d\d/\d\d/\d{4}$", r[0].strip()):
            continue
        sym = r[2].strip().lstrip("-")
        m = re.match(r"TSLA(\d\d)(\d\d)(\d\d)C([\d.]+)$", sym)
        if not m:
            continue
        a = r[1]
        kind = ("short_open" if "SOLD OPENING" in a else "short_close" if "BOUGHT CLOSING" in a else
                "long_open" if "BOUGHT OPENING" in a else "long_close" if "SOLD CLOSING" in a else "other")
        tr.append(dict(row=idx, date=datetime.strptime(r[0].strip(), "%m/%d/%Y").date(), symbol=sym,
                       exp=date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))), strike=float(m.group(4)),
                       price=money(r[3]), qty=abs(int(r[4])), amount=money(r[7]), kind=kind,
                       cat="long" if kind.startswith("long") or "(Margin)" in a else "covered"))
    return tr


def actual_cycles(trades):
    """Covered-call (short) legs: each sold-to-open lot matched FIFO to bought-to-close rows by symbol."""
    rel = [t for t in trades if t["cat"] == "covered" and t["kind"] in ("short_open", "short_close")]
    rel.sort(key=lambda t: (t["date"], -t["row"]))
    cycles, by_sym = [], defaultdict(list)
    for t in rel:
        if t["kind"] == "short_open":
            c = dict(symbol=t["symbol"], exp=t["exp"], strike=t["strike"], sale_date=t["date"], qty=t["qty"],
                     premium=t["amount"], pxv=t["price"] * t["qty"], closes=[], cq=0, buyback=0.0)
            cycles.append(c)
            by_sym[t["symbol"]].append(c)
        else:
            rem = t["qty"]
            for c in [c for c in by_sym[t["symbol"]] if c["cq"] < c["qty"]]:
                if rem <= 0:
                    break
                take = min(rem, c["qty"] - c["cq"])
                c["cq"] += take
                c["buyback"] += t["amount"] * take / t["qty"]
                c["closes"].append((t["date"], take, t["price"]))
                rem -= take
    for c in cycles:
        c["sale_px"] = c["pxv"] / c["qty"]
        c["net"] = c["premium"] + c["buyback"]
        c["close_date"] = max((x[0] for x in c["closes"]), default=None)
        cq = sum(x[1] for x in c["closes"])
        c["close_px"] = sum(x[1] * x[2] for x in c["closes"]) / cq if cq else None
    return cycles


# ---------------------------------------------------------------- strategy engine
def run_strategy(ch, close, wd=2, fill="bid", stop="strike", roll=True, slip=0.05, qty_for_week=None, roll_below=ROLL_BELOW, skip=None):
    """wd: sale weekday (2=Wed, 3=Thu). fill: 'bid' or 'mid' (mid - slip). stop: 'strike' | 'breakeven' | None.
    skip: optional callable(sale_day) -> True to sit out that week's new sale (a cheap call is then held to expiry, not rolled)."""
    sale_day = {}
    for d in ch.days:
        mon = monday(d)
        if d.weekday() == wd:
            sale_day[mon] = d
    if wd == 3:   # Thursday holiday -> Wednesday
        for d in ch.days:
            if d.weekday() == 2 and monday(d) not in sale_day:
                sale_day[monday(d)] = d
    open_t = None
    trades, weekrows = [], {}

    def do_sell(d, tag):
        nonlocal open_t
        mon = monday(d)
        snap = "10:30" if "10:30" in ch.snaps[d] else ch.snaps[d][1]
        spot = ch.spot[(d, snap)]
        tgt = mon + timedelta(days=7)
        exps = [e for e in ch.expiries(d, snap) if monday(e) == tgt]
        if not exps:
            weekrows[mon] = dict(action=tag + " (no expiry in data)")
            return
        exp = exps[0]
        k_ok = None
        for k in ch.strikes(d, snap, exp):
            if k >= OTM * spot:
                b, a = ch.quote(d, snap, exp, k) or (0, 0)
                if good_quote(b, a):
                    k_ok = (k, b, a)
                    break
        if not k_ok:
            weekrows[mon] = dict(action=tag + " (no valid strike)")
            return
        k, b, a = k_ok
        mid = (a + b) / 2
        px = b if fill == "bid" else max(0.01, round(mid - slip, 2))
        qty = qty_for_week(mon) if qty_for_week else DEFAULT_QTY
        t = dict(sale_day=d, week=mon, expiry=exp, strike=k, qty=qty, spot=spot, bid=b, ask=a, mid=mid, fill=px,
                 premium=sell_net(px, qty), exit_day=None, exit_type="open", exit_px=None, cost=0.0, net=None, tag=tag)
        trades.append(t)
        open_t = t
        weekrows[mon] = dict(action=tag, trade=t)

    def close_t(t, d, typ, px):
        nonlocal open_t
        t.update(exit_day=d, exit_type=typ, exit_px=px, cost=buy_cost(px, t["qty"]) if px > 0 else 0.0)
        t["net"] = t["premium"] - t["cost"]
        open_t = None

    for d in ch.days:
        mon = monday(d)
        if sale_day.get(mon) == d:
            if open_t is None:
                if skip is not None and skip(d):
                    weekrows[mon] = dict(action="SKIP (filter)")
                else:
                    do_sell(d, "SELL")
            elif monday(open_t["expiry"]) == mon:
                q = ch.quote(d, "10:30", open_t["expiry"], open_t["strike"])
                if q is None and open_t["strike"] >= 1.10 * ch.spot[(d, "10:30")]:
                    q = (0.0, 0.05)   # far-OTM strike no longer in the cached chain: worthless, buy back at the minimum tick
                if roll and q and (q[0] + q[1]) / 2 < roll_below and not (skip is not None and skip(d)):
                    close_t(open_t, d, "roll", q[1])
                    do_sell(d, "ROLL")
                else:
                    weekrows[mon] = dict(action="HOLD (expiry week)", trade=open_t)
            else:
                weekrows[mon] = dict(action="HOLD", trade=open_t)
        elif mon not in weekrows and open_t is not None and d.weekday() >= 2:
            pass
        cs = ch.close_snap(d)
        if open_t is not None:
            t = open_t
            q = ch.quote(d, cs, t["expiry"], t["strike"])
            spot = ch.spot[(d, cs)]
            if d == t["expiry"]:
                if close[d] > t["strike"]:
                    ask = q[1] if q and q[1] > 0 else max(close[d] - t["strike"], 0.01)
                    close_t(t, d, "expiry-ITM", ask)
                else:
                    close_t(t, d, "expired", 0.0)
            elif stop and q and d >= t["sale_day"]:
                lvl = STOP_MULT * t["fill"]
                thr = t["strike"] if stop == "strike" else t["strike"] + t["fill"]
                if q[1] >= lvl and spot > thr and d > t["sale_day"]:
                    close_t(t, d, "stop", q[1])
    # mark-to-market anything still open at the end of data
    if open_t is not None:
        d = ch.days[-1]
        q = ch.quote(d, ch.close_snap(d), open_t["expiry"], open_t["strike"])
        px = q[1] if q else 0.0
        open_t["mtm_px"] = px
        open_t["mtm_net"] = open_t["premium"] - buy_cost(px, open_t["qty"]) if px > 0 else open_t["premium"]
    # what the trade would have made if held to expiry (no stop / no early roll)
    for t in trades:
        e = t["expiry"]
        if e in close and e <= ch.days[-1]:
            if close[e] > t["strike"]:
                q = ch.quote(e, ch.close_snap(e), e, t["strike"])
                ask = q[1] if q and q[1] > 0 else max(close[e] - t["strike"], 0.01)
                t["hold_net"] = t["premium"] - buy_cost(ask, t["qty"])
            else:
                t["hold_net"] = t["premium"]
        else:
            t["hold_net"] = None
    return trades, weekrows, sale_day


def hold_value_actual(c, close, ch):
    """His short call's net if it had simply been held to expiry (same premium he got)."""
    e = c["exp"]
    if e not in close:
        return None
    if close[e] > c["strike"]:
        q = ch.quote(e, ch.close_snap(e), e, c["strike"])
        ask = q[1] if q and q[1] > 0 else max(close[e] - c["strike"], 0.01)
        return c["premium"] - buy_cost(ask, c["qty"])
    return c["premium"]


def net_of(t):
    if t["net"] is not None:
        return t["net"]
    return t.get("mtm_net", 0.0)


def f2(x):
    return "" if x is None else "%.2f" % x


def money_s(x):
    return "-$%s" % format(-x, ",.0f") if x < 0 else "$%s" % format(x, ",.0f")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/chains_databento")
    ap.add_argument("--history", default="history/trades_2026.tsv")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    ch = Chain(a.data)
    close, nfb = load_daily_close(ch, os.path.join(a.out, "tsla_daily_close.csv"))
    print("days %d (%s .. %s); closes from snapshot fallback: %d" % (len(ch.days), ch.days[0], ch.days[-1], nfb))
    # snapshot-vs-official close sanity
    dev = [abs(ch.spot[(d, ch.close_snap(d))] - close[d]) / close[d] for d in ch.days]
    print("15:55 snapshot spot vs official close: mean abs dev %.2f%%, max %.2f%%" % (100 * statistics.mean(dev), 100 * max(dev)))

    cyc = actual_cycles(load_actual(a.history)) if os.path.exists(a.history) else []
    print("actual cycles %d, premium %.2f, buybacks %.2f, net %.2f" % (
        len(cyc), sum(c["premium"] for c in cyc), sum(c["buyback"] for c in cyc), sum(c["net"] for c in cyc)))
    by_week = defaultdict(list)
    for c in cyc:
        by_week[monday(c["sale_date"])].append(c)
    qty_week = {}
    for w, cs in by_week.items():
        qty_week[w] = int(statistics.median([c["qty"] for c in cs]))
    typical = int(statistics.median([c["qty"] for c in cyc])) if cyc else DEFAULT_QTY
    qfw = lambda mon: qty_week.get(mon, typical)  # noqa

    configs = OrderedDict([
        ("primary", dict(wd=2, fill="bid", stop="strike", roll=True)),
        ("no_stop", dict(wd=2, fill="bid", stop=None, roll=True)),
        ("no_roll", dict(wd=2, fill="bid", stop="strike", roll=False)),
        ("hold_only", dict(wd=2, fill="bid", stop=None, roll=False)),
        ("stop_breakeven", dict(wd=2, fill="bid", stop="breakeven", roll=True)),
        ("roll_below_1.00", dict(wd=2, fill="bid", stop="strike", roll=True, roll_below=1.00)),
        ("roll_every_week", dict(wd=2, fill="bid", stop="strike", roll=True, roll_below=1e9)),
        ("mid_minus_5c", dict(wd=2, fill="mid", stop="strike", roll=True)),
        ("thursday", dict(wd=3, fill="bid", stop="strike", roll=True)),
        ("thursday_no_stop", dict(wd=3, fill="bid", stop=None, roll=True)),
    ])
    runs = {}
    for name, cfg in configs.items():
        runs[name] = run_strategy(ch, close, qty_for_week=qfw, **cfg)
    prim, prim_rows, prim_sale = runs["primary"]

    weeks = sorted({monday(d) for d in ch.days})
    first_act = min(by_week) if by_week else None
    last_act = max(c["close_date"] or c["exp"] for c in cyc) if cyc else None
    wA0, wA1 = (first_act, max(by_week)) if by_week else (None, None)
    w26 = monday(date(2026, 1, 7))  # first sale week of 2026

    def totals(trades, w0, w1):
        s = [t for t in trades if w0 <= t["week"] <= w1]
        return sum(net_of(t) for t in s), len(s)

    def act_total(w0, w1):
        return sum(c["net"] for w in by_week for c in by_week[w] if w0 <= w <= w1)

    # ---- variants table
    wend = weeks[-1]
    windows = OrderedDict([("A: actual window (Jan 7-Oct 23)", (wA0, wA1)), ("B: 2026 to Dec 9", (w26, wend)),
                           ("C: full data year (from Dec 10 2025)", (weeks[0], wend))])
    var_rows = []
    for name, (tr, wr, sd) in runs.items():
        row = {"variant": name}
        for wn, (w0, w1) in windows.items():
            n, k = totals(tr, w0, w1)
            row[wn] = n
            row[wn + " trades"] = k
        var_rows.append(row)
    act_row = {"variant": "ACTUAL (short calls only)"}
    for wn, (w0, w1) in windows.items():
        act_row[wn] = act_total(w0, w1)
        act_row[wn + " trades"] = sum(len(by_week[w]) for w in by_week if w0 <= w <= w1)
    var_rows.insert(0, act_row)

    # ---- weekly comparison (primary and thursday)
    def week_table(run):
        tr, wr, sd = run
        out = []
        cum_s = cum_a = 0.0
        for w in weeks:
            wrow = wr.get(w, {})
            t = wrow.get("trade") if wrow.get("action", "").startswith(("SELL", "ROLL")) else None
            cs = by_week.get(w, [])
            s_net = net_of(t) if t else 0.0
            a_net = sum(c["net"] for c in cs)
            if w >= w26 or True:
                cum_s += s_net
                cum_a += a_net
            ref_day = sd.get(w) or (w + timedelta(days=2))
            snap_spot = ch.spot.get((ref_day, "10:30"))
            out.append(dict(
                week=w, s_sale_day=t["sale_day"] if t else None, in_actual_window=(wA0 <= w <= wA1) if wA0 else False, sale_day=sd.get(w), spot=snap_spot,
                s_action=wrow.get("action", "-"), s_expiry=t["expiry"] if t else None, s_strike=t["strike"] if t else None,
                s_qty=t["qty"] if t else None, s_fill=t["fill"] if t else None, s_exit_type=t["exit_type"] if t else None,
                s_exit_day=t["exit_day"] if t else None, s_exit_px=t["exit_px"] if t else None,
                s_hold_net=t["hold_net"] if t else None, s_net=s_net if t else None,
                a_n=len(cs), a_sale_day=cs[0]["sale_date"] if cs else None,
                a_expiry=cs[0]["exp"] if cs else None, a_strike=cs[0]["strike"] if cs else None,
                a_qty=sum(c["qty"] for c in cs) if cs else None,
                a_sale_px=(sum(c["sale_px"] * c["qty"] for c in cs) / sum(c["qty"] for c in cs)) if cs else None,
                a_exit_day=max((c["close_date"] for c in cs if c["close_date"]), default=None),
                a_exit_px=(sum(c["close_px"] * c["qty"] for c in cs if c["close_px"] is not None) /
                           max(1, sum(c["qty"] for c in cs if c["close_px"] is not None))) if cs else None,
                a_net=a_net if cs else None, diff=s_net - a_net, cum_s=cum_s, cum_a=cum_a))
        return out

    wk = week_table(runs["primary"])
    wk_thu = week_table(runs["thursday"])

    # ---- decomposition (primary)
    def decompose(run, w0, w1):
        tr, wr, sd = run
        comp = OrderedDict((k, 0.0) for k in [
            "skipped weeks (strategy sold, he did not)", "strike choice & entry (strike, entry day, fill price)",
            "panic buybacks (he paid >=50% of premium back early)", "roll timing: his early cheap buybacks",
            "roll timing: weeks the strategy held/was idle but he traded", "stop rule (strategy)", "early roll rule (strategy)"])
        K = list(comp)
        detail = []
        for w in weeks:
            if not (w0 <= w <= w1):
                continue
            wrow = wr.get(w, {})
            t = wrow.get("trade") if wrow.get("action", "").startswith(("SELL", "ROLL")) else None
            cs = by_week.get(w, [])
            S = net_of(t) if t else 0.0
            A = sum(c["net"] for c in cs)
            parts = defaultdict(float)
            if not cs and t:
                parts[K[0]] = S
            elif cs and not t:
                parts[K[4]] = -A
            elif cs and t:
                Hs = 0.0
                for c in cs:
                    h = hold_value_actual(c, close, ch)
                    h = c["net"] if h is None else h
                    Hs += h
                    kept = c["net"] / c["premium"] if c["premium"] else 1
                    early = bool(c["close_date"]) and c["close_date"] < c["exp"] and c["net"] != h
                    if early:
                        parts[K[2] if kept < 0.5 else K[3]] += h - c["net"]
                hs = t["hold_net"] if t["hold_net"] is not None else S
                parts[K[1]] += hs - Hs
                if t["exit_type"] == "stop":
                    parts[K[5]] += S - hs
                elif t["exit_type"] == "roll":
                    parts[K[6]] += S - hs
                elif t["exit_type"] == "open":
                    parts[K[1]] += S - hs
                tot_check = sum(parts.values())
                # Anything not captured (partial-expiry effects) goes to strike/entry
                parts[K[1]] += (S - A) - tot_check
            else:
                pass
            if cs and t is None:
                pass
            for k, v in parts.items():
                comp[k] += v
            detail.append((w, S - A, dict(parts)))
        return comp, detail

    decomp = {wn: decompose(runs["primary"], w0, w1)[0] for wn, (w0, w1) in windows.items()}
    decomp_detail = decompose(runs["primary"], wA0, wA1)[1] if wA0 else []

    # ---- calibration of his fills vs data
    calib = []
    for c in cyc:
        d = c["sale_date"]
        if d not in ch.snaps:
            continue
        best = None
        for hh in ch.snaps[d]:
            q = ch.quote(d, hh, c["exp"], c["strike"])
            if q:
                mid = (q[0] + q[1]) / 2
                if best is None or abs(mid - c["sale_px"]) < abs(best[1] - c["sale_px"]):
                    best = (hh, mid, q[0], q[1])
        if best:
            calib.append((c, best))
    cal_bid = [c["sale_px"] - b[2] for c, b in calib]
    cal_mid = [c["sale_px"] - b[1] for c, b in calib]
    spots_at_sale = []
    otm_actual = []
    for c in cyc:
        d = c["sale_date"]
        if d in ch.snaps:
            snap = min(ch.snaps[d], key=lambda h: abs(int(h[:2]) * 60 + int(h[3:]) - 630))
            otm_actual.append(c["strike"] / ch.spot[(d, snap)] - 1)
    otm_strat = [t["strike"] / t["spot"] - 1 for t in prim]


    # ---- per-variant exit statistics and cumulative series
    stats = {}
    for name, (tr, wr_, sd) in runs.items():
        st = {}
        for wn, (w0, w1) in windows.items():
            ts = [t for t in tr if w0 <= t["week"] <= w1]
            ex = defaultdict(int)
            for t in ts:
                ex[t["exit_type"]] += 1
            nets = [net_of(t) for t in ts]
            st[wn] = dict(trades=len(ts), exits=dict(ex), premium=sum(t["premium"] for t in ts),
                          buybacks=sum(t["cost"] for t in ts), wins=sum(1 for x in nets if x > 0),
                          worst=min(nets) if nets else 0.0, loss_total=sum(x for x in nets if x < 0),
                          avg_fill=statistics.mean([t["fill"] for t in ts]) if ts else 0.0)
        stats[name] = st
    act_stats = {}
    for wn, (w0, w1) in windows.items():
        cs = [c for w in by_week for c in by_week[w] if w0 <= w <= w1]
        act_stats[wn] = dict(trades=len(cs), premium=sum(c["premium"] for c in cs), buybacks=-sum(c["buyback"] for c in cs),
                             wins=sum(1 for c in cs if c["net"] > 0), worst=min((c["net"] for c in cs), default=0.0),
                             loss_total=sum(c["net"] for c in cs if c["net"] < 0), avg_fill=statistics.mean([c["sale_px"] for c in cs]) if cs else 0.0)
    cum_rows = []
    cum = {n: 0.0 for n in runs}
    cum_act = 0.0
    for w in weeks:
        row = {"week": w}
        cum_act += sum(c["net"] for c in by_week.get(w, []))
        row["actual"] = cum_act
        for name, (tr, wr_, sd) in runs.items():
            cum[name] += sum(net_of(t) for t in tr if t["week"] == w)
            row[name] = cum[name]
        cum_rows.append(row)

    # ---- write CSVs
    def w_csv(name, rows, fields):
        with open(os.path.join(a.out, name), "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            wr.writeheader()
            for r in rows:
                wr.writerow({k: (d2s(v) if isinstance(v, date) else ("%.2f" % v if isinstance(v, float) else v))
                             for k, v in r.items()})
    fields = list(wk[0].keys())
    w_csv("backtest_weekly.csv", wk, fields)
    w_csv("backtest_weekly_thursday.csv", wk_thu, fields)
    allt = []
    for name, (tr, wr_, sd) in runs.items():
        for t in tr:
            allt.append(dict(variant=name, sale_day=t["sale_day"], week=t["week"], expiry=t["expiry"], strike=t["strike"],
                             qty=t["qty"], spot=t["spot"], bid=t["bid"], ask=t["ask"], fill=t["fill"], premium_net=t["premium"],
                             exit_type=t["exit_type"], exit_day=t["exit_day"], exit_px=t["exit_px"], buyback_cost=t["cost"],
                             net=net_of(t), hold_net=t["hold_net"], open_mtm=t.get("mtm_net")))
    w_csv("backtest_trades_all_variants.csv", allt, list(allt[0].keys()))
    vf = list(var_rows[0].keys())
    w_csv("backtest_variants.csv", var_rows, vf)
    w_csv("backtest_cumulative.csv", cum_rows, list(cum_rows[0].keys()))
    with open(os.path.join(a.out, "backtest_decomposition.csv"), "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["component"] + list(windows))
        for k in decomp["A: actual window (Jan 7-Oct 23)"]:
            wr.writerow([k] + ["%.2f" % decomp[wn][k] for wn in windows])
    # actual cycles
    ac = [dict(sale_day=c["sale_date"], expiry=c["exp"], strike=c["strike"], qty=c["qty"], sale_px=c["sale_px"],
               premium_net=c["premium"], buyback=c["buyback"], close_day=c["close_date"], close_px=c["close_px"], net=c["net"],
               hold_net=hold_value_actual(c, close, ch)) for c in cyc]
    if ac:
        w_csv("actual_cycles.csv", ac, list(ac[0].keys()))

    # ---- markdown
    L = []
    P = L.append
    P("# TSLA covered calls: strategy back-test vs actual, 2026\n")
    P("Cached Databento cbbo-1m snapshots (%s to %s), 8 snapshots/day. Generated by backtest/strategy_backtest.py.\n" % (ch.days[0], ch.days[-1]))
    P("## Totals by variant (net $, after commissions and fees)\n")
    P("| Variant | " + " | ".join(windows) + " |")
    P("|---|" + "---|" * len(windows))
    for r in var_rows:
        P("| %s | " % r["variant"] + " | ".join("%s (%d)" % (money_s(r[wn]), r[wn + " trades"]) for wn in windows) + " |")
    P("\n## Where the difference comes from (primary vs actual)\n")
    P("| Component | " + " | ".join(windows) + " |")
    P("|---|" + "---|" * len(windows))
    for k in decomp["A: actual window (Jan 7-Oct 23)"]:
        P("| %s | " % k + " | ".join(money_s(decomp[wn][k]) for wn in windows) + " |")
    P("| **Total difference** | " + " | ".join(money_s(sum(decomp[wn].values())) for wn in windows) + " |")
    P("\n## Week by week (primary: Wednesday, bid fill, stop + early roll)\n")
    P("| Week of | Strategy | Exp | Strike | Qty | Fill | Exit | Net | His trade | Strike | Sale | Exit | Net | Diff | Cum strat | Cum actual |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in wk:
        P("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["week"], r["s_action"], d2s(r["s_expiry"]), r["s_strike"] or "", r["s_qty"] or "", f2(r["s_fill"]),
            ("%s %s @%s" % (r["s_exit_type"], d2s(r["s_exit_day"])[5:], f2(r["s_exit_px"]))) if r["s_exit_type"] else "",
            money_s(r["s_net"]) if r["s_net"] is not None else "", ("%d sale(s) %s" % (r["a_n"], d2s(r["a_sale_day"])[5:])) if r["a_n"] else "none",
            r["a_strike"] or "", f2(r["a_sale_px"]),
            ("%s @%s" % (d2s(r["a_exit_day"])[5:], f2(r["a_exit_px"]))) if r["a_n"] else "",
            money_s(r["a_net"]) if r["a_net"] is not None else "", money_s(r["diff"]), money_s(r["cum_s"]), money_s(r["cum_a"])))
    P("\n## Calibration\n")
    if calib:
        P("- His actual sale price vs the cached quote nearest in price on the sale day (%d sales): mean (his price - bid) = $%.3f, mean (his price - mid) = $%.3f." % (
            len(calib), statistics.mean(cal_bid), statistics.mean(cal_mid)))
        P("- Mean OTM%% at sale: his %.1f%%, strategy %.1f%%." % (100 * statistics.mean(otm_actual), 100 * statistics.mean(otm_strat)))
    P("- 15:55 snapshot spot vs official close: mean abs %.2f%%, max %.2f%%." % (100 * statistics.mean(dev), 100 * max(dev)))
    open(os.path.join(a.out, "backtest_summary.md"), "w").write("\n".join(L) + "\n")
    # JSON for the page
    js = dict(variants=[{k: v for k, v in r.items()} for r in var_rows], decomp=decomp,
              windows={k: [d2s(v[0]), d2s(v[1])] for k, v in windows.items()},
              calib=dict(n=len(calib), bid=statistics.mean(cal_bid) if calib else None, mid=statistics.mean(cal_mid) if calib else None,
                         otm_actual=statistics.mean(otm_actual) if otm_actual else None, otm_strat=statistics.mean(otm_strat)),
              dev=[statistics.mean(dev), max(dev)], stats=stats, act_stats=act_stats)
    json.dump(js, open(os.path.join(a.out, "backtest_summary.json"), "w"), indent=1, default=str)
    print("wrote", a.out)
    for r in var_rows:
        print("%-28s" % r["variant"], " | ".join("%10s (%d)" % (money_s(r[wn]), r[wn + " trades"]) for wn in windows))
    print("DECOMP")
    for wn in windows:
        print(wn, {k[:22]: round(v) for k, v in decomp[wn].items()}, round(sum(decomp[wn].values())))


if __name__ == "__main__":
    main()
