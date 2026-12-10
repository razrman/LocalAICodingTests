#!/usr/bin/env python3
"""John's "after a losing week" rule: the week after a losing week (the previous call expired ITM at a loss), either widen the
strike to H in {106, 107, 108, 110}% or skip the sale; return to 104% after a winning (or skipped) week. Variant "until win":
keep widening / skipping until a week would have won at 104%.

Lookahead: a call sold on Wednesday expires the NEXT Friday, so at the next Wednesday's sale the previous call is still open.
Two signals, both known at the sale moment (10:00 ET):
  S1 "settled": outcome of the most recent call that has ALREADY expired (sold two weeks earlier, expired last Friday).
  S2 "open call": the still-open call sold last week is in the money at the sale moment (spot from put-call parity at 10:00
     above its strike). This is "losing so far", not settled.
Outcome of a week = option-only net of the plain 104% hold-to-expiry trade (ITM bought back at the expiry 15:55 ask).
A skipped week has no premium; the hypothetical 104% result of that week is used to decide when to return (variant until win).
Both cached years: 2025 (sales Dec 10 2024 - Dec 9 2025) and 2026 (Dec 10 2025 - Dec 9 2026). Bid and mid fills.
"""
import json, os, sys
from collections import OrderedDict
from datetime import date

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
HS = (106, 107, 108, 110)
SKIP = "skip"
STREAKS = OrderedDict([
    ("Apr 16 - May 7 2025", (date(2025, 4, 16), date(2025, 5, 7))),
    ("Sep 3 - 10 2025", (date(2025, 9, 3), date(2025, 9, 10))),
    ("Apr 29 - May 6 2026", (date(2026, 4, 29), date(2026, 5, 6))),
])


def signals(seq):
    """seq: list of 104% trades in sale-date order (with 'spot10' = parity spot at the sale moment).
    Returns per index: s1 (settled loss known), s2 (open previous call ITM now), and base loss flag."""
    out = []
    for i, t in enumerate(seq):
        # S1: most recent trade whose expiry is before this sale day
        prev = [u for u in seq[:i] if u["expiry"] < t["sale_day"]]
        s1 = bool(prev) and prev[-1]["net"] <= 0
        # S2: the previous sale's call, if still open at this sale
        s2 = False
        if i >= 1:
            u = seq[i - 1]
            if u["expiry"] > t["sale_day"] and t["spot10"] is not None:
                s2 = t["spot10"] > u["strike"]
        out.append((s1, s2))
    return out


def defensive_flags(seq, sig, which, persist):
    """which: 0 = S1, 1 = S2. persist: False = one-shot (defensive only when the signal is on), True = until a 104% week wins."""
    flags = []
    state = False
    for i, t in enumerate(seq):
        on = sig[i][which]
        if not persist:
            flags.append(on)
            continue
        if which == 0:
            # settled outcomes known before this sale: enter on a settled loss, leave on a settled win
            prev = [u for u in seq[:i] if u["expiry"] < t["sale_day"]]
            if prev:
                state = prev[-1]["net"] <= 0
        else:
            # open-call signal: enter when the open call is ITM; leave when it is not AND the last settled call won
            prev = [u for u in seq[:i] if u["expiry"] < t["sale_day"]]
            if on:
                state = True
            elif prev and prev[-1]["net"] > 0:
                state = False
        flags.append(state)
    return flags


def main():
    Q = th.Quotes(os.path.join(ROOT, "reports", "y2025", "quotes_merged.csv"))
    spots = th.load_spots(os.path.join(ROOT, "reports", "y2025", "spots_merged.csv"))
    close = th.load_close(os.path.join(ROOT, "reports", "y2025", "tsla_daily_close.csv"))
    close.update(th.load_close(os.path.join(ROOT, "reports", "tsla_daily_close.csv")))
    opens, closes = aa.load_ohlc(os.path.join(ROOT, "reports", "y2025", "tsla_daily_ohlc.csv"))
    o26, c26 = aa.load_ohlc(os.path.join(ROOT, "reports", "tsla_daily_ohlc.csv"))
    opens.update(o26); closes.update(c26)
    years = OrderedDict([("2025", Y25), ("2026", Y26)])
    results = OrderedDict(); rows_out = []; sig_rows = []
    for wd, dname in ((2, "Wednesday"), (3, "Thursday")):
        for fill in ("bid", "mid"):
            lt = {lv: [t for t in sd.run_otm(Q, spots, close, wd, fill, lv / 100) if t["status"] in ("ITM", "expired")]
                  for lv in (104,) + HS}
            base = sorted(lt[104], key=lambda t: t["sale_day"])
            for t in base:
                t["spot10"] = fg.parity_spot(Q, t["sale_day"], "10:00", t["expiry"])
                if t["spot10"] is None:
                    t["spot10"] = spots.get((t["sale_day"], "10:00"))
            sig = signals(base)
            for t, (s1, s2) in zip(base, sig):
                sig_rows.append(dict(sale=dname, fill=fill, sale_day=t["sale_day"], expiry=t["expiry"], strike=t["strike"], net=t["net"], s1_settled_loss=s1, s2_open_itm=s2))
            by_level = {lv: {t["sale_day"]: t for t in lt[lv]} for lv in (104,) + HS}
            rules = OrderedDict([("fixed 104%", None)])
            for which, sname in ((0, "S1 settled"), (1, "S2 open call")):
                for persist, pname in ((False, "one week"), (True, "until win")):
                    for act in ["widen %d%%" % h for h in HS] + ["skip"]:
                        rules["%s | %s | %s" % (sname, pname, act)] = (which, persist, act)
            for rname, spec in rules.items():
                recs = []
                flags = [False] * len(base) if spec is None else defensive_flags(base, sig, spec[0], spec[1])
                for i, b in enumerate(base):
                    if spec is None or not flags[i]:
                        t = dict(b); t["action"] = "104"; t["skipped"] = False
                    elif spec[2] == "skip":
                        t = dict(b); t.update(premium=0.0, cost=0.0, net=0.0, status="skipped", skipped=True, strike=None, action="skip")
                    else:
                        h = int(spec[2].split()[1].rstrip("%"))
                        src = by_level[h].get(b["sale_day"], b)
                        t = dict(src); t["skipped"] = False; t["action"] = "widen %d" % h
                    t["base_net"] = b["net"]; t["base_premium"] = b["premium"]; t["defensive"] = flags[i]
                    recs.append(t)
                traded = [t for t in recs if not t["skipped"]]
                acct_rows, _ = aa.account_series(traded, Q, opens, closes, "next_open", Q.days[0])
                for yn, (w0, w1) in years.items():
                    inside = [t for t in recs if w0 <= t["sale_day"] <= w1]
                    tr = [t for t in inside if not t["skipped"]]
                    cum, peak, mdd = 0.0, 0.0, 0.0
                    for t in sorted(tr, key=lambda t: t["expiry"]):
                        cum += t["net"]; peak = max(peak, cum); mdd = max(mdd, peak - cum)
                    acc = aa.window_result(acct_rows, w0, w1)
                    aff = [t for t in inside if t["defensive"] and spec is not None]
                    given = sum(t["net"] - t["base_net"] for t in aff if t["base_net"] > 0)
                    saved = sum(t["net"] - t["base_net"] for t in aff if t["base_net"] <= 0)
                    st = {}
                    for sn, (a, b_) in STREAKS.items():
                        st[sn] = dict(rule=sum(t["net"] for t in inside if a <= t["sale_day"] <= b_),
                                      base=sum(t["base_net"] for t in inside if a <= t["sale_day"] <= b_))
                    results["%s | %s | %s | %s" % (dname, fill, rname, yn)] = dict(
                        weeks=len(inside), traded=len(tr), net=sum(t["net"] for t in tr), max_dd=mdd,
                        acct_vs_bh=acc["diff"], acct=acc["strategy_change"], bh=acc["bh_change"],
                        defensive_weeks=len(aff), skipped=len(inside) - len(tr), given_up_in_winning=given, saved_in_losing=saved,
                        streaks=st)
                for t in recs:
                    rows_out.append(dict(sale_day_name=dname, fill_name=fill, rule=rname, **{k: v for k, v in t.items() if k not in ("q",)}))
    o = os.path.join(ROOT, "reports", "afterloss")
    os.makedirs(o, exist_ok=True)
    pd.DataFrame(rows_out).to_csv(os.path.join(o, "after_losing_week_trades.csv"), index=False)
    pd.DataFrame(sig_rows).to_csv(os.path.join(o, "after_losing_week_signals.csv"), index=False)
    json.dump(results, open(os.path.join(o, "after_losing_week_summary.json"), "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
