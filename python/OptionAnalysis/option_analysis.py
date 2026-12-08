#!/usr/bin/env python3
"""OptionAnalysis: covered-call (default) or LEAP-diagonal income estimate from Yahoo Finance.

Default mode is a covered call: you own 100 shares per contract and sell short-dated OTM calls
against them. With --leap the long side is an ITM LEAP call instead (LEAP diagonal /
poor-man's covered call); the LEAP chain is only fetched in that mode.

Schedule: short legs use Friday expirations only (or the Thursday expiration of a
holiday-shortened week). Each is sold on the Wednesday (or Thursday, --sell-day) of the prior
week, about 8-9 days before expiry. Expirations whose sell date has passed are skipped.

For each leg the script shows John's three outcome zones at expiration, with probabilities from a
risk-neutral lognormal model: (1) expires worthless, (2) partial gain (ITM but below strike +
premium), (3) above strike + premium. In covered-call mode zone 3 is "called away / opportunity
cost", not a cash loss. A scenario table shows short-leg, long-side (shares or LEAP) and combined
P/L, and payoff charts are saved as PNGs.

Only contracts with trustworthy quotes are used (see README, "Contract selection rules").

Data source: Yahoo's v7 options endpoint with the cookie + crumb flow (direct requests).
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
from zoneinfo import ZoneInfo

requests = None  # imported lazily in new_session(), so --help never loads requests/urllib3

# ---- Parameters (defaults; override on the command line, e.g. --ticker AAPL --leapmonth 12) ----
ticker = "TSLA"
itmleap = .8
weeklyotm = 1.04
leapyear = 2028
leapmonth = 1
contracts = 5

UTC = dt.timezone.utc
ET = ZoneInfo("America/New_York")
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
CRUMB_URLS = ['https://query2.finance.yahoo.com/v1/test/getcrumb',
              'https://query1.finance.yahoo.com/v1/test/getcrumb']
OPTIONS_URLS = ['https://query2.finance.yahoo.com/v7/finance/options/',
                'https://query1.finance.yahoo.com/v7/finance/options/']


class YahooError(Exception):
    pass


class HelpFormatter(argparse.ArgumentDefaultsHelpFormatter, argparse.RawDescriptionHelpFormatter):
    """Show each flag's default (once), and keep the description/epilog line breaks."""

    def _get_help_string(self, action):
        h = action.help or ""
        # Skip "(default: ...)" when there is no meaningful default, or the help text already states it.
        if action.default is None or action.default is argparse.SUPPRESS or "(default" in h:
            return h
        return super()._get_help_string(action)


HELP_DESCRIPTION = """OptionAnalysis: estimate weekly short-call income from Yahoo Finance option chains.

Default mode is a COVERED CALL on shares you own (100 shares per contract). With --leap the long side
is an ITM LEAP call instead (LEAP diagonal / poor-man's covered call); the LEAP chain is only fetched
in that mode.

The short legs use Friday expirations (or the Thursday of a holiday-shortened week). Each is sold on
the Wednesday (--sell-day thu: Thursday) of the prior week, about 8-9 days before expiry; expirations
whose sell date has passed are skipped. Leg 1 is priced with its live quote; later legs are
Black-Scholes estimates at their own sell time. A weekly income table shows per-week and average
weekly income.

For each leg the script shows the three outcomes at expiration with model probabilities:
  1) expires worthless, 2) partial gain (ITM but below strike + premium), 3) above strike + premium
(in covered-call mode: called away / opportunity cost). It also prints a scenario table, saves payoff
chart PNGs, shows a 0-100 momentum / fear-&-greed score, and, when an open short call is given (flags
or positions.json), a Wednesday/Thursday roll recommendation with a stop-loss status (OK/WATCH/STOP).
"""

HELP_EPILOG = """examples:
  python3 option_analysis.py
      Basic run: TSLA covered call, 5 legs, each sold on the Wednesday of the prior week.
  python3 option_analysis.py --weeklyotm 1.055
      Short-call strikes about 5.5% OTM (listed strike nearest 1.055 x spot).
  python3 option_analysis.py --positions positions.json
      Add the roll recommendation and stop-loss check for the open short call(s) in positions.json
      (see positions.example.json).
  python3 option_analysis.py --leap --leapyear 2028 --leapmonth 1
      LEAP diagonal: long ITM LEAP (0.8 x spot) instead of shares.
  python3 option_analysis.py --sell-day thu
      Assume each short call is sold on the Thursday of the prior week instead of Wednesday.
"""


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="option_analysis.py",
        description=HELP_DESCRIPTION,
        epilog=HELP_EPILOG,
        formatter_class=HelpFormatter,
    )
    c = p.add_argument_group('core')
    c.add_argument('--ticker', default=ticker, help="underlying symbol")
    c.add_argument('--contracts', type=int, default=contracts,
                   help="number of short-call contracts (100 shares each)")
    c.add_argument('--weeklyotm', type=float, default=weeklyotm,
                   help="short-call target strike as a fraction of spot (1.04 = 4%% OTM)")
    c.add_argument('--weeks', type=int, default=5, help="number of weekly short-leg expirations to plan")
    c.add_argument('--sell-day', choices=['wed', 'thu'], default='wed',
                   help="day of the prior week on which each weekly short call is sold")
    c.add_argument('--rate', type=float, default=0.04,
                   help="risk-free rate for the Black-Scholes / lognormal model")

    l = p.add_argument_group('covered call vs --leap')
    l.add_argument('--leap', action='store_true',
                   help="LEAP diagonal mode: long ITM LEAP instead of owned shares (default: covered call on shares)")
    l.add_argument('--itmleap', type=float, default=itmleap,
                   help="--leap only: LEAP strike as a fraction of spot (0.8 = 20%% ITM)")
    l.add_argument('--leapyear', type=int, default=leapyear, help="--leap only: LEAP expiration year")
    l.add_argument('--leapmonth', type=int, default=leapmonth, choices=range(1, 13),
                   help="--leap only: LEAP expiration month")

    g = p.add_argument_group('quote quality')
    g.add_argument('--max-spread', type=float, default=0.15,
                   help="max (ask - bid) / mid for a trustworthy quote (0.15 = 15%%)")
    g.add_argument('--max-abs-spread', type=float, default=0.10,
                   help="a spread this small in dollars always passes the spread check (cheap OTM calls)")
    g.add_argument('--max-trade-age', type=int, default=2,
                   help="max trading days (weekdays) since the contract last traded")
    g.add_argument('--min-open-interest', type=int, default=10,
                   help="min open interest + today's volume (0 disables)")
    g.add_argument('--strike-window', type=float, default=0.05,
                   help="candidate strikes must be within this fraction of spot from the target strike")
    g.add_argument('--term-ratio', type=float, default=1.5,
                   help="a short leg is stale if its mid exceeds this multiple of the lowest later-expiration "
                        "mid at the same strike")

    r = p.add_argument_group('roll recommendation & positions (open short call)')
    r.add_argument('--current-strike', type=float, help="strike of the open short call")
    r.add_argument('--current-expiry', metavar='YYYY-MM-DD', help="expiration of the open short call")
    r.add_argument('--sell-date', metavar='YYYY-MM-DD', help="date the open short call was sold")
    r.add_argument('--sell-spot', type=float, help="stock price when the open short call was sold")
    r.add_argument('--sell-premium', type=float, help="premium per share received for the open short call")
    r.add_argument('--current-premium', type=float, help="alias for --sell-premium")
    r.add_argument('--positions', metavar='FILE',
                   help="positions JSON file (default: positions.json next to the script, if it exists)")
    r.add_argument('--as-of-day', choices=['mon', 'tue', 'wed', 'thu', 'fri'],
                   help="decision day for the roll rules (default: today's weekday)")
    r.add_argument('--roll-threshold', type=float, default=0.50,
                   help="roll now if the buyback ask is at most this many dollars")
    r.add_argument('--roll-pct', type=float, default=0.10,
                   help="roll now if the buyback ask is at most this fraction of the original premium")
    r.add_argument('--near-strike', type=float, default=0.03,
                   help="'near the strike' if spot is within this fraction below the strike")
    r.add_argument('--roll-delta', type=float, default=0.30,
                   help="'near the strike' if the call delta is at least this")
    r.add_argument('--record', action='store_true',
                   help="append the suggested next-week call to the positions file (default: only print it)")

    st = p.add_argument_group('stop-loss check (open short call)')
    st.add_argument('--stop-pct', type=float, default=180,
                    help="stop level: current buyback ask as %% of the original premium (0 = off)")
    st.add_argument('--stop-delta', type=float, default=0.60,
                    help="confirmation A: call delta at least this")

    m = p.add_argument_group('momentum / fear-&-greed')
    m.add_argument('--momentum', action=argparse.BooleanOptionalAction, default=True,
                   help="compute the 0-100 momentum score (--no-momentum disables)")
    m.add_argument('--greed-otm-bump', type=float, default=0.02,
                   help="extra OTM distance (fraction of spot) suggested when the score is Extreme Greed")
    m.add_argument('--momentum-adjust', action='store_true',
                   help="apply the suggested OTM bump to the short-leg target strike (default: suggest only)")

    o = p.add_argument_group('output / charts')
    o.add_argument('--chart', action=argparse.BooleanOptionalAction, default=True,
                   help="save payoff chart PNGs (--no-chart disables)")
    o.add_argument('--output-dir', metavar='DIR',
                   default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output'),
                   help="folder for chart PNGs")
    return p.parse_args(argv)


def exp_date(unix):
    """Yahoo expiration timestamps are midnight UTC of the expiration day.
    Use UTC so the printed date matches the contract (local time shows the day before)."""
    return dt.datetime.fromtimestamp(unix, UTC).date()


def new_session():
    global requests
    if requests is None:
        import requests as _requests
        requests = _requests
    s = requests.Session()
    s.headers.update({'User-Agent': UA, 'Accept': 'application/json,text/plain,*/*'})
    for url in ('https://fc.yahoo.com', 'https://finance.yahoo.com'):
        try:
            s.get(url, timeout=20)
        except requests.RequestException:
            continue
        if s.cookies:
            break
    return s


def get_crumb(s):
    problems = []
    for url in CRUMB_URLS:
        try:
            r = s.get(url, timeout=20)
        except requests.RequestException as e:
            problems.append(f"{url}: {e}")
            continue
        crumb = r.text.strip()
        if r.status_code == 200 and crumb and len(crumb) < 32 and '<' not in crumb and ' ' not in crumb:
            return crumb
        problems.append(f"{url}: HTTP {r.status_code}, body {crumb[:80]!r}")
    raise YahooError("Could not get a Yahoo crumb. " + " | ".join(problems))


def fetch_chain(s, ticker, crumb, date=None):
    """Return the optionChain result dict for ticker (optionally for one expiration unix date)."""
    params = {'crumb': crumb}
    if date is not None:
        params['date'] = date
    problems = []
    for base in OPTIONS_URLS:
        try:
            r = s.get(base + ticker, params=params, timeout=30)
        except requests.RequestException as e:
            problems.append(f"{base}: {e}")
            continue
        try:
            data = r.json()
        except ValueError:
            problems.append(f"{base}: HTTP {r.status_code}, non-JSON body {r.text[:120]!r}")
            continue
        chain = data.get('optionChain') or {}
        result = chain.get('result')
        if r.status_code == 200 and result:
            return result[0]
        err = chain.get('error') or (data.get('finance') or {}).get('error')
        problems.append(f"{base}: HTTP {r.status_code}, error {err}")
    raise YahooError(f"Option chain request failed for {ticker}. " + " | ".join(problems))


def calls_of(chain):
    return ((chain.get('options') or [{}])[0]).get('calls') or []


# ---------------- quote quality ----------------

def bid_ask(opt):
    return (opt.get('bid') or 0), (opt.get('ask') or 0)


def mid_price(opt):
    bid, ask = bid_ask(opt)
    if bid > 0 and ask > 0:
        return (bid + ask) / 2
    return None


def trading_days_between(d1, d2):
    """Number of weekdays in (d1, d2]. Market holidays are not excluded (slightly lenient)."""
    if d2 <= d1:
        return 0
    n, d = 0, d1
    while d < d2:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def quote_problems(opt, a, today_et):
    """Reasons this contract's own quote is not trustworthy (empty list = OK)."""
    reasons = []
    bid, ask = bid_ask(opt)
    if bid <= 0 or ask <= 0:
        reasons.append("no bid" if bid <= 0 else "no ask")
    else:
        mid = (bid + ask) / 2
        if (ask - bid) / mid > a.max_spread and (ask - bid) > a.max_abs_spread:
            reasons.append(f"wide spread {(ask - bid) / mid * 100:.0f}%")
    ltd = opt.get('lastTradeDate')
    if ltd:
        lt_day = dt.datetime.fromtimestamp(ltd, ET).date()
        age = trading_days_between(lt_day, today_et)
        if age > a.max_trade_age:
            reasons.append(f"last traded {lt_day:%b %d} ({age} trading days ago)")
    else:
        reasons.append("no last-trade date")
    if a.min_open_interest > 0:
        activity = (opt.get('openInterest') or 0) + (opt.get('volume') or 0)
        if activity < a.min_open_interest:
            reasons.append(f"open interest + volume {activity} < {a.min_open_interest}")
    return reasons


def same_strike(calls, strike):
    for c in calls:
        if abs(c['strike'] - strike) < 1e-6:
            return c
    return None


def term_structure_problem(opt, later_chains, a, today_et):
    """Short legs: flag a mid far above the same strike at later expirations.
    Call prices should not fall as expiration moves out, so an earlier expiration priced well
    above a later one is a stale quote. Reference = the lowest mid among later expirations
    (up to 2 ahead) at the same strike, ignoring later quotes that fail their own checks.
    If a later expiration does not list the strike, its nearest listed strike (within 1%) is used."""
    mid = mid_price(opt)
    if mid is None:
        return None
    refs = []
    for d, calls in later_chains:
        c = same_strike(calls, opt['strike'])
        if c is None:
            near = min(calls, key=lambda x: abs(x['strike'] - opt['strike']), default=None)
            if near is not None and abs(near['strike'] - opt['strike']) <= 0.01 * opt['strike']:
                c = near
        if c is None or quote_problems(c, a, today_et):
            continue
        m = mid_price(c)
        if m:
            refs.append((m, d, c['strike']))
    if not refs:
        return None
    m, d, k = min(refs)
    if mid > a.term_ratio * m:
        where = "same strike" if abs(k - opt['strike']) < 1e-6 else f"${k:g} strike"
        return (f"mid ${mid:.2f} is {mid / m:.1f}x the lowest later-expiration mid ${m:.2f} "
                f"({d:%b %d}, {where})")
    return None


def select_contract(calls, target, spot, a, today_et, otm, later_chains=()):
    """Rank candidates by distance from target and return (chosen, skipped, nearest).
    otm=True: short calls with strike > spot. otm=False: LEAP calls with strike < spot."""
    window = a.strike_window * spot
    pool = [c for c in calls if (c['strike'] > spot if otm else c['strike'] < spot)]
    nearest = min(pool, key=lambda c: abs(c['strike'] - target)) if pool else None
    cands = sorted([c for c in pool if abs(c['strike'] - target) <= window],
                   key=lambda c: (abs(c['strike'] - target), c['strike']))
    skipped = []
    for c in cands:
        reasons = quote_problems(c, a, today_et)
        if later_chains:
            t = term_structure_problem(c, later_chains, a, today_et)
            if t:
                reasons.append(t)
        if not reasons:
            return c, skipped, nearest
        skipped.append((c, reasons))
    return None, skipped, nearest


def nearest_listed_otm(calls, target, spot):
    """Listed call with strike > spot nearest to target (tie -> higher strike)."""
    pool = [c for c in calls if c['strike'] > spot]
    if not pool:
        return None
    return min(pool, key=lambda c: (abs(c['strike'] - target), -c['strike']))


def fmt_contract(c):
    bid, ask = bid_ask(c)
    return f"${c['strike']:g} call (bid ${bid:.2f} / ask ${ask:.2f})"


def money(x):
    if abs(x) < 0.5:
        return "$0"
    return f"${x:,.0f}"




# ---------------- schedule: Friday expirations, sold the prior week's Wed/Thu ----------------

SELL_DAY_OFFSET = {'wed': 2, 'thu': 3}  # weekday index (Mon=0)


def week_monday(d):
    return d - dt.timedelta(days=d.weekday())


def sell_date_for(exp_d, sell_day):
    """Wednesday/Thursday of the week before the expiration's week (Mon-Sun weeks)."""
    return week_monday(exp_d) - dt.timedelta(days=7) + dt.timedelta(days=SELL_DAY_OFFSET[sell_day])


def weekly_expirations(exp_dates):
    """One expiration per calendar week: the Friday, or a Thursday when Yahoo lists no Friday that
    week (holiday-shortened week, e.g. Christmas / New Year's Day on a Friday)."""
    weeks = {}
    for u in sorted(exp_dates):
        d = exp_date(u)
        weeks.setdefault(week_monday(d), []).append((d, u))
    out = []
    for mon in sorted(weeks):
        items = weeks[mon]
        fri = [x for x in items if x[0].weekday() == 4]
        thu = [x for x in items if x[0].weekday() == 3]
        if fri:
            out.append({'unix': fri[0][1], 'date': fri[0][0], 'holiday_thu': False})
        elif thu:
            out.append({'unix': thu[0][1], 'date': thu[0][0], 'holiday_thu': True})
    return out


def plan_legs(exp_dates, today, sell_day, n):
    """Return (legs, skipped) where legs are the next n weekly expirations whose sell date is today or later."""
    legs, skipped = [], []
    for w in weekly_expirations(exp_dates):
        if w['date'] < today:
            continue
        w = dict(w, sell=sell_date_for(w['date'], sell_day))
        if w['sell'] < today:
            skipped.append(w)
            continue
        legs.append(w)
        if len(legs) >= n:
            break
    return legs, skipped


# ---------------- lognormal model ----------------

def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs_call(S, K, T, r, sigma, q=0.0):
    if T <= 0 or sigma <= 0:
        return max(0.0, S * math.exp(-q * max(T, 0)) - K * math.exp(-r * max(T, 0)))
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    return S * math.exp(-q * T) * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)


def bs_vega(S, K, T, r, sigma, q=0.0):
    if T <= 0 or sigma <= 0:
        return 0.0
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sq
    return S * math.exp(-q * T) * norm_pdf(d1) * math.sqrt(T)


def implied_vol(price, S, K, T, r, q=0.0):
    """Bisection; None if price is outside no-arbitrage bounds."""
    if T <= 0 or price is None:
        return None
    intrinsic = max(0.0, S * math.exp(-q * T) - K * math.exp(-r * T))
    if price <= intrinsic + 1e-6 or price >= S:
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if bs_call(S, K, T, r, mid, q) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def prob_below(X, S, T, r, sigma, q=0.0):
    """Risk-neutral P(S_T <= X) under lognormal dynamics."""
    if X <= 0:
        return 0.0
    if T <= 0 or sigma <= 0:
        fwd = S * math.exp((r - q) * T)
        return 1.0 if fwd <= X else 0.0
    sq = sigma * math.sqrt(T)
    return norm_cdf((math.log(X / S) - (r - q - 0.5 * sigma * sigma) * T) / sq)


def years_between(start, end):
    return max(0.0, (end - start).total_seconds() / (365.0 * 24 * 3600))


def expiry_moment(d):
    """Equity options stop trading at 4:00 PM ET on expiration day."""
    return dt.datetime.combine(d, dt.time(16, 0), ET)


def sell_moment(d):
    """Assume the short call is sold at 4:00 PM ET on the sell day."""
    return dt.datetime.combine(d, dt.time(16, 0), ET)


def contract_iv(opt, S, T, r):
    """Prefer an IV solved from the mid quote with our own Black-Scholes (consistent with repricing);
    fall back to Yahoo's impliedVolatility."""
    m = mid_price(opt)
    iv = implied_vol(m, S, opt['strike'], T, r)
    if iv:
        return iv, 'mid'
    y = opt.get('impliedVolatility')
    if y and y > 0.01:
        return y, 'Yahoo'
    return None, None


# ---------------- outcomes: zones, probabilities, scenarios, charts ----------------

def short_leg_pl(S, K, P, mult):
    """Short call P/L per position at expiry."""
    return (P - max(S - K, 0.0)) * mult


def zone_label(zone, leap_mode):
    if zone == 1:
        return "Expires worthless"
    if zone == 2:
        return "Partial gain"
    return "Loss (short leg)" if leap_mode else "Called away / opportunity cost"


def leg_outcomes(leg, spot, a, now_et, leap_info):
    """Compute zones, probabilities, scenarios for one selected short leg."""
    K = leg['strike']
    P = leg['mid']
    C = a.contracts
    mult = 100 * C
    # Horizon = this leg's own holding period, sell day -> expiry (~9 days), not now -> expiry.
    T = leg.get('T_hold') or years_between(now_et, expiry_moment(leg['date']))
    T_now = years_between(now_et, expiry_moment(leg['date']))
    sigma = leg['iv']
    be = K + P
    p1 = prob_below(K, spot, T, a.rate, sigma)
    p12 = prob_below(be, spot, T, a.rate, sigma)
    probs = [p1, max(0.0, p12 - p1), max(0.0, 1.0 - p12)]
    move = spot * sigma * math.sqrt(T) if sigma else None
    out = {'K': K, 'P': P, 'breakeven': be, 'T': T, 'T_now': T_now, 'sigma': sigma, 'probs': probs, 'move': move,
           'full_credit': P * mult, 'scenarios': []}

    # Scenario prices
    pts = [(spot * 0.95, 'spot -5%'), (K, 'strike K'), (K + P / 2, 'K + P/2'), (be, 'K + P (breakeven)'),
           (spot * 1.05, 'spot +5%'), (spot * 1.10, 'spot +10%'), (spot * 1.15, 'spot +15%')]
    merged = []
    for price, label in sorted(pts, key=lambda x: x[0]):
        if merged and abs(merged[-1][0] - price) < 0.005 * spot:
            merged[-1][1] += ' / ' + label
        else:
            merged.append([price, label])
    for price, label in merged:
        row = {'S': price, 'label': label, 'short': short_leg_pl(price, K, P, mult)}
        if leap_info:
            lv = bs_call(price, leap_info['K'], max(leap_info['T'] - T_now, 0), a.rate, leap_info['iv']) * mult
            row['long'] = lv - leap_info['model_now'] * mult
        else:
            row['long'] = (price - spot) * mult  # shares
        row['combined'] = row['short'] + row['long']
        if not leap_info:
            # covered call vs just holding the shares = short-call P/L
            row['vs_hold'] = row['short']
        out['scenarios'].append(row)

    # Risk-neutral expected value of the short leg: E[payoff] = e^{rT} * BS call
    if sigma:
        e_payoff = math.exp(a.rate * T) * bs_call(spot, K, T, a.rate, sigma)
        out['ev_short'] = (P - e_payoff) * mult
    else:
        out['ev_short'] = None
    return out


def print_leg_outcomes(i, leg, o, spot, a, leap_mode):
    C = a.contracts
    K, P, be = o['K'], o['P'], o['breakeven']
    days = o['T'] * 365
    iv_txt = f"{o['sigma'] * 100:.1f}% ({leg['iv_src']})" if o['sigma'] else "n/a"
    print(f"    Outcome zones at expiration (K ${K:g}, premium P ${P:.2f}/share, breakeven K+P ${be:.2f}):")
    z3 = zone_label(3, leap_mode)
    if leap_mode:
        z3_note = "short-leg loss grows $1 per $1 above breakeven"
    else:
        z3_note = (f"shares called at K; profit capped at {money((K - spot) * 100 * C + o['full_credit'])}, "
                   f"upside above K given up")
    rows = [(1, "Expires worthless", f"S <= ${K:.2f}", f"keep full credit {money(o['full_credit'])}"),
            (2, "Partial gain", f"${K:.2f} < S < ${be:.2f}", "short-leg gain P-(S-K) > 0, shrinking to 0"),
            (3, z3, f"S >= ${be:.2f}", z3_note)]
    wname = max(len(r[1]) for r in rows)
    wrange = max(len(r[2]) for r in rows)
    for z, name, rng, note in rows:
        print(f"      Zone {z}  {name:<{wname}}  {rng:<{wrange}}  {note:<62}  probability {o['probs'][z - 1] * 100:5.1f}%")
    if o['move']:
        print(f"      1-sigma expected move: ±${o['move']:.2f} (±{o['move'] / spot * 100:.1f}%), "
              f"range ${spot * math.exp(-o['sigma'] * math.sqrt(o['T'])):.2f} – ${spot * math.exp(o['sigma'] * math.sqrt(o['T'])):.2f}"
              f"   [IV {iv_txt}, {days:.1f} days sell→expiry, r {a.rate * 100:.1f}%, risk-neutral lognormal]")
    if o['ev_short'] is not None:
        if leg.get('live_leg', True):
            print(f"      Risk-neutral expected short-leg P/L: {money(o['ev_short'])} "
                  f"(live quote priced over now→expiry, {o.get('T_now', o['T']) * 365:.1f} days; "
                  f"probabilities use the {o['T'] * 365:.0f}-day sell→expiry horizon)")
        else:
            print(f"      Risk-neutral expected short-leg P/L: {money(o['ev_short'])} "
                  f"(≈0 by construction: the premium is the model value over the same sell→expiry horizon)")

    long_hdr = "LEAP chg" if leap_mode else "Shares P/L"
    extra_hdr = "" if leap_mode else "  vs hold shares"
    print(f"    Scenario at expiry ({'LEAP diagonal' if leap_mode else 'covered call'}):")
    print(f"      {'Underlying':>10}  {'Scenario':<26} {'Short P/L':>10} {long_hdr:>10} {'Combined':>10}{extra_hdr}")
    for r in o['scenarios']:
        extra = f"  {money(r['vs_hold']):>14}" if not leap_mode else ""
        print(f"      {r['S']:>10.2f}  {r['label']:<26} {money(r['short']):>10} {money(r['long']):>10} "
              f"{money(r['combined']):>10}{extra}")


def make_charts(legs, spot, a, leap_mode, outdir):
    os.environ.setdefault('MPLCONFIGDIR', os.path.join(outdir, '.mpl'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    os.makedirs(outdir, exist_ok=True)
    mult = 100 * a.contracts
    mode = 'LEAP diagonal' if leap_mode else 'covered call'
    suffix = 'leap' if leap_mode else 'covered_call'

    def draw(ax, leg, title):
        o = leg['outcomes']
        K, P = o['K'], o['P']
        xs = [spot * (0.75 + 0.5 * j / 400) for j in range(401)]
        short = [short_leg_pl(x, K, P, mult) / 1000 for x in xs]
        if leap_mode:
            li = leg['leap_info']
            comb = [(short_leg_pl(x, K, P, mult) +
                     (bs_call(x, li['K'], max(li['T'] - o.get('T_now', o['T']), 0), a.rate, li['iv']) - li['model_now']) * mult) / 1000
                    for x in xs]
        else:
            comb = [(short_leg_pl(x, K, P, mult) + (x - spot) * mult) / 1000 for x in xs]
        xmin, xmax = xs[0], xs[-1]
        ax.axvspan(xmin, K, color='#2ca02c', alpha=0.12)
        ax.axvspan(K, K + P, color='#ffcc00', alpha=0.18)
        ax.axvspan(K + P, xmax, color='#d62728', alpha=0.12)
        ax.plot(xs, short, color='#1f4e79', lw=2, label='Short call P/L')
        ax.plot(xs, comb, color='#7b2cbf', lw=2, ls='--', label=f'Combined ({mode}) P/L')
        ax.axhline(0, color='black', lw=0.8)
        for x, col in ((spot, 'gray'), (K, '#2ca02c'), (K + P, '#d62728')):
            ax.axvline(x, color=col, lw=1, ls=':')
        # leave room at the top for the legend and the key-price labels
        ymin, ymax = ax.get_ylim()
        ax.set_ylim(ymin, ymax + 0.38 * (ymax - ymin))
        ymin, ymax = ax.get_ylim()
        span = ymax - ymin
        for (x, lab, col), frac in zip(((spot, f'spot ${spot:.0f}', 'dimgray'), (K, f'K ${K:g}', '#1b6e1b'),
                                       (K + P, f'K+P ${K + P:.1f}', '#a11d1d')), (0.80, 0.87, 0.94)):
            ax.annotate(lab, xy=(x, ymin + frac * span), xytext=(6, 0), textcoords='offset points',
                        fontsize=7, color=col, va='center', ha='left',
                        bbox=dict(boxstyle='round,pad=0.15', fc='white', ec='none', alpha=0.7))
        ytxt = ymin + 0.05 * span
        pr = o['probs']
        ax.text((xmin + K) / 2, ytxt, f"Zone 1\nworthless\n{pr[0] * 100:.0f}%", ha='center', fontsize=7, color='#1b6e1b')
        z3 = "loss" if leap_mode else "called away /\nopportunity cost"
        ax.text((K + P + xmax) / 2, ytxt, f"Zone 3\n{z3}\n{pr[2] * 100:.0f}%", ha='center', fontsize=7, color='#a11d1d')
        z2_txt = f"Zone 2 partial gain (yellow band, ${K:g}–${K + P:.2f}): {pr[1] * 100:.0f}%"
        ax.set_xlim(xmin, xmax)
        ax.set_title(title, fontsize=9)
        ax.set_xlabel(f"{a.ticker} price at expiration", fontsize=8)
        ax.set_ylabel("P/L ($000)", fontsize=8)
        ax.tick_params(labelsize=7)
        ax.legend(fontsize=7, loc='upper left')
        ax.text(0.01, 0.80, z2_txt, transform=ax.transAxes, fontsize=7, color='#8a6d00', va='top',
                bbox=dict(boxstyle='round,pad=0.2', fc='#fff8d6', ec='none', alpha=0.8))

    paths = []
    if legs:
        fig, ax = plt.subplots(figsize=(9, 5.5))
        leg = legs[0]
        draw(ax, leg, f"{a.ticker} {mode}: leg 1, sell {leg['sell']:%a %b %d} → expires {leg['date']:%a %b %d, %Y}, "
                      f"${leg['strike']:g} call, {a.contracts} contracts"
                      + ("" if leg.get('live_leg', True) else ", estimated at sell time"))
        fig.tight_layout()
        p = os.path.join(outdir, f'payoff_leg1_{suffix}.png')
        fig.savefig(p, dpi=130)
        plt.close(fig)
        paths.append(p)

        n = len(legs)
        cols = 3 if n > 4 else 2
        rows = math.ceil(n / cols)
        fig, axes = plt.subplots(rows, cols, figsize=(5.2 * cols, 3.8 * rows), squeeze=False)
        for j, leg in enumerate(legs):
            draw(axes[j // cols][j % cols], leg,
                 f"Leg {j + 1}: sell {leg['sell']:%b %d} → exp {leg['date']:%b %d} ${leg['strike']:g}c "
                 f"({'live quote' if leg.get('live_leg', True) else 'est. at sell time'})")
        for j in range(n, rows * cols):
            axes[j // cols][j % cols].axis('off')
        fig.suptitle(f"{a.ticker} {mode}: outcome zones for each short leg", fontsize=11)
        fig.tight_layout()
        p = os.path.join(outdir, f'payoff_all_legs_{suffix}.png')
        fig.savefig(p, dpi=120)
        plt.close(fig)
        paths.append(p)
    return paths



# ---------------- roll recommendation for an open short call ----------------

def bs_delta_call(S, K, T, r, sigma, q=0.0):
    if T <= 0 or sigma <= 0:
        return 1.0 if S > K else 0.0
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    return math.exp(-q * T) * norm_cdf(d1)


DAY_INDEX = {'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}


def load_positions(a):
    """Open short calls from --positions file and/or --current-* flags (flags win if both given)."""
    positions = []
    path = a.positions
    if path is None:
        default = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'positions.json')
        path = default if os.path.exists(default) else None
    if path:
        try:
            with open(path) as f:
                data = json.load(f)
            items = data.get('positions', data) if isinstance(data, dict) else data
            for it in items:
                positions.append(dict(it, source=os.path.basename(path)))
        except (OSError, ValueError) as e:
            print(f"WARNING: could not read positions file {path}: {e}", file=sys.stderr)
    if a.current_strike is not None or a.current_expiry is not None:
        if a.current_strike is None or a.current_expiry is None:
            print("WARNING: --current-strike and --current-expiry must be given together; ignoring.", file=sys.stderr)
        else:
            positions = [p for p in positions if p.get('ticker', a.ticker).upper() != a.ticker.upper()]
            positions.append({'ticker': a.ticker, 'strike': a.current_strike, 'expiry': a.current_expiry,
                              'contracts': a.contracts, 'sell_date': a.sell_date, 'sell_spot': a.sell_spot,
                              'sell_premium': a.sell_premium if a.sell_premium is not None else a.current_premium,
                              'source': 'command line'})
    return positions


def decision_day(a, today_et):
    if a.as_of_day:
        return a.as_of_day
    wd = today_et.weekday()
    return ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'][wd]


def days_to_thursday(day):
    """Calendar days from the decision day to Thursday of the same week (0 if Thursday or later)."""
    return max(0, 3 - DAY_INDEX[day])


def next_weekly_after(exp_dates, d):
    for w in weekly_expirations(exp_dates):
        if w['date'] > d:
            return w
    return None



# ---------------- momentum / "fear & greed" heuristic (0 = extreme fear, 100 = extreme greed) ----------------

# Weights (relative; normalized to sum to 1). Tweak here.
MOMENTUM_WEIGHTS = {
    'rsi14': 0.15,
    'sma20': 0.10,
    'sma50': 0.10,
    'sma200': 0.05,
    'ret5': 0.10,
    'ret20': 0.10,
    'macd': 0.10,
    'high52': 0.10,
    'iv_premium': 0.10,
    'pc_volume': 0.05,
    'pc_oi': 0.05,
}
CHART_URLS = ['https://query1.finance.yahoo.com/v8/finance/chart/',
              'https://query2.finance.yahoo.com/v8/finance/chart/']


def clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def scale(x, bearish, bullish):
    """Linear map: x == bearish → 0, x == bullish → 100 (works in either direction)."""
    if bullish == bearish:
        return 50.0
    return clamp((x - bearish) / (bullish - bearish) * 100.0)


def fetch_history(s, ticker, crumb):
    problems = []
    for base in CHART_URLS:
        try:
            r = s.get(base + ticker, params={'range': '1y', 'interval': '1d', 'crumb': crumb}, timeout=30)
            data = r.json()
        except (requests.RequestException, ValueError) as e:
            problems.append(f"{base}: {e}")
            continue
        res = (data.get('chart') or {}).get('result')
        if r.status_code == 200 and res:
            res = res[0]
            q = res['indicators']['quote'][0]
            adj = (res['indicators'].get('adjclose') or [{}])[0].get('adjclose')
            closes = adj if adj and all(v is not None for v in adj) else q.get('close')
            rows = [(t, c, h) for t, c, h in zip(res['timestamp'], closes, q.get('high')) if c is not None]
            return [c for _, c, _ in rows], [h if h is not None else c for _, c, h in rows]
        problems.append(f"{base}: HTTP {r.status_code}")
    raise YahooError("Could not fetch price history. " + " | ".join(problems))


def sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def ema_series(vals, n):
    k = 2 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + l) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def macd_hist(closes):
    if len(closes) < 35:
        return None, None
    m = [a - b for a, b in zip(ema_series(closes, 12), ema_series(closes, 26))]
    sig = ema_series(m, 9)
    h = [a - b for a, b in zip(m, sig)]
    return h[-1], h[-1] - h[-2]


def realized_vol(closes, n=20):
    if len(closes) <= n:
        return None
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - n, len(closes))]
    mu = sum(rets) / n
    var = sum((x - mu) ** 2 for x in rets) / (n - 1)
    return math.sqrt(var) * math.sqrt(252)


def atm_iv_and_pc(s, ticker, crumb, exp_dates, spot, today, now_et):
    """ATM IV (avg of ATM call & put mid-implied) and put/call volume & OI ratios from the next 2 weekly expirations."""
    weekly = [w for w in weekly_expirations(exp_dates) if w['date'] >= today][:2]
    ivs = []
    pv = cv = poi = coi = 0.0
    used = []
    for w in weekly:
        try:
            ch = fetch_chain(s, ticker, crumb, w['unix'])
        except YahooError:
            continue
        opt = (ch.get('options') or [{}])[0]
        calls, puts = opt.get('calls') or [], opt.get('puts') or []
        T = years_between(now_et, expiry_moment(w['date']))
        for side in (calls, puts):
            if not side:
                continue
            k = min(side, key=lambda x: abs(x['strike'] - spot))
            m = mid_price(k)
            if m and T > 0:
                if side is calls:
                    iv = implied_vol(m, spot, k['strike'], T, 0.04)
                else:
                    # put via put-call parity: C = P + S e^{-qT} - K e^{-rT}
                    c_equiv = m + spot - k['strike'] * math.exp(-0.04 * T)
                    iv = implied_vol(c_equiv, spot, k['strike'], T, 0.04)
                if iv:
                    ivs.append(iv)
        pv += sum(x.get('volume') or 0 for x in puts)
        cv += sum(x.get('volume') or 0 for x in calls)
        poi += sum(x.get('openInterest') or 0 for x in puts)
        coi += sum(x.get('openInterest') or 0 for x in calls)
        used.append(w['date'])
    return (sum(ivs) / len(ivs) if ivs else None), (pv / cv if cv else None), (poi / coi if coi else None), used


def momentum_score(s, ticker, crumb, exp_dates, spot, today, now_et):
    closes, highs = fetch_history(s, ticker, crumb)
    last = closes[-1]
    comps = []  # (key, description, raw text, score)

    r = rsi(closes)
    if r is not None:
        comps.append(('rsi14', 'RSI(14)', f"{r:.1f}", clamp(r)))
    for n, key in ((20, 'sma20'), (50, 'sma50'), (200, 'sma200')):
        m = sma(closes, n)
        if m:
            pct = (last / m - 1) * 100
            band = {20: 6, 50: 10, 200: 20}[n]
            comps.append((key, f"Price vs {n}-day SMA", f"{pct:+.1f}% (SMA ${m:.2f})", scale(pct, -band, band)))
    for n, key, band in ((5, 'ret5', 6), (20, 'ret20', 12)):
        if len(closes) > n:
            pct = (last / closes[-1 - n] - 1) * 100
            comps.append((key, f"{n}-day return", f"{pct:+.1f}%", scale(pct, -band, band)))
    h, slope = macd_hist(closes)
    if h is not None:
        base = 70 if h > 0 else 30
        base += 15 if slope > 0 else -15
        comps.append(('macd', 'MACD histogram', f"{h:+.2f}, {'rising' if slope > 0 else 'falling'}", clamp(base)))
    hi = max([x for x in highs if x is not None] + [last])
    dd = (last / hi - 1) * 100
    comps.append(('high52', 'Distance from 52-week high', f"{dd:+.1f}% (high ${hi:.2f})", scale(dd, -30, 0)))

    iv, pcv, pcoi, used = atm_iv_and_pc(s, ticker, crumb, exp_dates, spot, today, now_et)
    rv = realized_vol(closes)
    if iv and rv:
        prem = (iv / rv - 1) * 100
        comps.append(('iv_premium', 'ATM IV vs 20-day realized vol', f"IV {iv * 100:.1f}% / RV {rv * 100:.1f}% ({prem:+.0f}%)",
                      scale(prem, 60, -30)))
    if pcv:
        comps.append(('pc_volume', 'Put/call volume (next 2 weekly)', f"{pcv:.2f}", scale(pcv, 1.3, 0.5)))
    if pcoi:
        comps.append(('pc_oi', 'Put/call open interest (next 2 weekly)', f"{pcoi:.2f}", scale(pcoi, 1.5, 0.6)))

    wsum = sum(MOMENTUM_WEIGHTS[k] for k, *_ in comps)
    score = sum(MOMENTUM_WEIGHTS[k] * sc for k, _, _, sc in comps) / wsum if wsum else 50.0
    label = momentum_label(score)
    ret5 = (last / closes[-6] - 1) * 100 if len(closes) > 5 else 0
    stabilizing = (slope is not None and slope > 0) and ret5 > -1
    return {'score': score, 'label': label, 'components': comps, 'stabilizing': stabilizing,
            'macd_slope': slope, 'ret5': ret5, 'history_days': len(closes),
            'sma5': sma(closes, 5), 'last_close': last}


def momentum_label(score):
    if score < 20:
        return 'Extreme Fear'
    if score < 40:
        return 'Fear'
    if score < 60:
        return 'Neutral'
    if score < 80:
        return 'Greed'
    return 'Extreme Greed'


def covered_call_read(m, a):
    lab = m['label']
    if lab in ('Extreme Fear', 'Fear'):
        if m['stabilizing']:
            return ("favorable for selling covered calls (weak but stabilizing momentum); normal OTM target", 0.0, False)
        return ("favorable for premium, but trend still falling; normal OTM target, watch the downside on the shares", 0.0, False)
    if lab == 'Neutral':
        return ("favorable for selling covered calls; normal OTM target", 0.0, False)
    if lab == 'Greed':
        return (f"uptrend: somewhat higher called-away risk; consider a slightly farther OTM strike "
                f"(+{a.greed_otm_bump * 100:.0f}% of spot)", a.greed_otm_bump / 2, False)
    return (f"strong uptrend / greed: higher called-away risk; suggest a farther OTM strike "
            f"(+{a.greed_otm_bump * 100:.0f}% of spot) or skipping a week", a.greed_otm_bump, True)


def print_momentum(m, a):
    print(f"Momentum / fear-&-greed heuristic for {a.ticker} (0 = extreme fear, 100 = extreme greed; "
          f"{m['history_days']} daily closes):")
    wsum = sum(MOMENTUM_WEIGHTS[k] for k, *_ in m['components'])
    print(f"  {'Component':<40} {'Value':<34} {'Score':>6} {'Weight':>7}")
    for k, desc, raw, sc in m['components']:
        print(f"  {desc:<40} {raw:<34} {sc:>6.0f} {MOMENTUM_WEIGHTS[k] / wsum * 100:>6.0f}%")
    read, bump, skip = covered_call_read(m, a)
    print(f"  Composite: {m['score']:.0f}/100 → {m['label']}")
    print(f"  Covered-call read: {read}")
    print("  (Heuristic from price history and the option chain, not a forecast.)\n")
    return bump, skip


def roll_recommendation(pos, s, crumb, base_exp_dates, spot, a, today_et, now_et, leap_mode, momentum=None):
    tk = pos.get('ticker', a.ticker).upper()
    K = float(pos['strike'])
    expiry = dt.date.fromisoformat(pos['expiry'])
    C = int(pos.get('contracts') or a.contracts)
    mult = 100 * C
    sell_prem = pos.get('sell_premium')
    sell_spot = pos.get('sell_spot')
    sell_date = pos.get('sell_date')
    day = decision_day(a, today_et)

    print(f"\n=== Roll check: open short {tk} ${K:g} call expiring {expiry:%a %b %d, %Y} ({C} contracts) "
          f"[from {pos.get('source', '?')}] ===")

    exp_unix = next((u for u in base_exp_dates if exp_date(u) == expiry), None)
    if exp_unix is None:
        print(f"  Yahoo does not list an expiration on {expiry}. Listed: "
              + ", ".join(str(exp_date(u)) for u in base_exp_dates[:8]) + " ...")
        return None
    calls = calls_of(fetch_chain(s, tk, crumb, exp_unix))
    cur = same_strike(calls, K)
    if cur is None:
        print(f"  No ${K:g} call listed for {expiry}.")
        return None
    bid, ask = bid_ask(cur)
    mid = mid_price(cur)
    T = years_between(now_et, expiry_moment(expiry))
    iv, iv_src = contract_iv(cur, spot, T, a.rate)
    delta = bs_delta_call(spot, K, T, a.rate, iv) if iv else None
    buyback = ask if ask > 0 else (mid or 0)

    # inputs
    print(f"  Inputs (live from Yahoo): spot ${spot:.2f}; ${K:g} call bid ${bid:.2f} / ask ${ask:.2f}"
          f"{'' if mid is None else f' / mid ${mid:.2f}'}; IV {iv * 100:.1f}% ({iv_src})" if iv else
          f"  Inputs (live from Yahoo): spot ${spot:.2f}; ${K:g} call bid ${bid:.2f} / ask ${ask:.2f}; IV n/a")
    sold = []
    if sell_date:
        sold.append(f"sold {sell_date}")
    if sell_spot:
        sold.append(f"stock ${float(sell_spot):.2f}")
    if sell_prem:
        sold.append(f"premium ${float(sell_prem):.2f}")
    if sold:
        print(f"  At sell time: " + ", ".join(sold))
    itm = spot > K
    dist = (K - spot) / K * 100  # positive = OTM
    print(f"  Spot vs strike: ${spot:.2f} vs ${K:g} → {'ITM' if itm else 'OTM'} by {abs(dist):.1f}% of strike"
          + (f"; delta {delta:.2f}" if delta is not None else ""))
    if sell_spot:
        mv = (spot - float(sell_spot)) / float(sell_spot) * 100
        print(f"  Stock move since sale: ${float(sell_spot):.2f} → ${spot:.2f} ({mv:+.1f}%)")
    captured_pct = None
    if sell_prem:
        sp = float(sell_prem)
        captured = (sp - buyback) * mult
        captured_pct = (sp - buyback) / sp * 100 if sp else None
        resid_pct = buyback / sp * 100 if sp else None
        print(f"  Premium captured so far: ${sp:.2f} − buyback ask ${buyback:.2f} = ${sp - buyback:.2f}/share "
              f"({money(captured)} for {C} contracts, {captured_pct:.0f}% of original premium)")
        print(f"  Residual value (buyback ask) as % of original premium: {resid_pct:.0f}%")
    print(f"  Decision day: {day.capitalize()}{' (simulated with --as-of-day)' if a.as_of_day else ''}; "
          f"days to expiry {(expiry - today_et).days}")

    # next weekly expiration (Friday or holiday Thursday)
    nxt = next_weekly_after(base_exp_dates, expiry)
    next_calls = []
    if nxt:
        try:
            next_calls = calls_of(fetch_chain(s, tk, crumb, nxt['unix']))
        except YahooError as e:
            print(f"  Could not fetch next expiration: {e}")

    def next_quote(strike_target, same=None):
        if same is not None:
            c = same_strike(next_calls, same)
            return c, []
        later = []
        chosen, skipped, _ = select_contract(next_calls, strike_target, spot, a, today_et, otm=True)
        return chosen, skipped

    target = spot * a.weeklyotm
    nxt_target, _ = next_quote(target) if next_calls else (None, [])
    nxt_same = same_strike(next_calls, K) if next_calls else None

    def fmt_next(c):
        if c is None:
            return "n/a"
        b, k = bid_ask(c)
        m = mid_price(c)
        return f"bid ${b:.2f} / ask ${k:.2f}" + (f" / mid ${m:.2f}" if m is not None else "")

    # Thursday estimate for the current call (same spot & IV, fewer days)
    thu_days = days_to_thursday(day)
    thu_val = None
    if iv:
        T_thu = max(T - thu_days / 365.0, 1e-6)
        thu_val = bs_call(spot, K, T_thu, a.rate, iv)

    cheap_dollar = buyback <= a.roll_threshold
    cheap_pct = (sell_prem is not None and float(sell_prem) > 0 and buyback / float(sell_prem) <= a.roll_pct)
    cheap = cheap_dollar or cheap_pct
    near = (not itm) and (0 <= dist <= a.near_strike * 100 or (delta is not None and delta >= a.roll_delta))
    early = DAY_INDEX[day] <= 2  # Wednesday or earlier

    def roll_numbers(c, label):
        if c is None:
            print(f"    {label}: no trustworthy next-week call found")
            return None
        m = mid_price(c)
        net = (m or 0) - buyback
        print(f"    {label}: {nxt['date']:%a %b %d} ${c['strike']:g} call {fmt_next(c)} → net roll "
              f"{'+' if net >= 0 else '−'}${abs(net):.2f}/share ({money(net * mult)} for {C} contracts, "
              f"{'credit' if net >= 0 else 'debit'})")
        return net

    record = None
    if itm:
        rec_txt = "THE SHORT CALL BE ASSIGNED (LEAP)" if leap_mode else "SHARES BE CALLED AWAY"
        print(f"  RECOMMENDATION: ROLL UP-AND-OUT or LET {rec_txt} — the ${K:g} call is ITM "
              f"(spot ${spot:.2f}).")
        if nxt:
            roll_numbers(nxt_same, "Roll out, same strike")
            if nxt_target is not None and (nxt_same is None or abs(nxt_target['strike'] - K) > 1e-6):
                roll_numbers(nxt_target, f"Roll up-and-out to target ({a.weeklyotm} × spot)")
        called_pl = (K - float(sell_spot)) * mult if sell_spot else None
        prem_total = float(sell_prem) * mult if sell_prem else 0
        away_lbl = "Let the short call be assigned (exercise the LEAP)" if leap_mode else "Let shares be called away"
        long_noun = "long leg" if leap_mode else "shares"
        print(f"    Assignment risk: high while ITM near expiry; assignment can also happen early (e.g. before a dividend).")
        price_word = "underlying" if leap_mode else "stock"
        if sell_spot:
            print(f"    {away_lbl}: {long_noun} at ${K:g} (bought/valued at ${float(sell_spot):.2f}) "
                  f"+ premium ${float(sell_prem or 0):.2f} → {money(called_pl + prem_total)} vs sell-time {price_word} price.")
        else:
            print(f"    {away_lbl}: {long_noun} at ${K:g}, premium kept"
                  + (f" ${float(sell_prem):.2f}" if sell_prem else "") + ".")
        record = nxt_target or nxt_same
    elif cheap and early:
        why = []
        if cheap_dollar:
            why.append(f"buyback ask ${buyback:.2f} <= ${a.roll_threshold:.2f}")
        if cheap_pct:
            why.append(f"residual {buyback / float(sell_prem) * 100:.0f}% of original premium <= {a.roll_pct * 100:.0f}%")
        nxt_txt = ""
        if nxt_target is not None:
            nxt_txt = (f", sell next {nxt['date']:%a %b %d}'s ${nxt_target['strike']:g} call at "
                       f"~${mid_price(nxt_target):.2f}")
        print(f"  RECOMMENDATION: ROLL NOW ({day.capitalize()}): buy back at ~${buyback:.2f}{nxt_txt}.")
        print(f"    Why: {'; '.join(why)}; decision day is {day.capitalize()} (Wednesday or earlier).")
        roll_numbers(nxt_target, "Next-week call to sell (sell-to-open)")
        record = nxt_target
    elif near and early:
        print(f"  RECOMMENDATION: WAIT until Thursday to buy back — spot is close to the strike / delta is elevated.")
        reasons = []
        if 0 <= dist <= a.near_strike * 100:
            reasons.append(f"spot is {dist:.1f}% below the strike (threshold {a.near_strike * 100:.0f}%)")
        if delta is not None and delta >= a.roll_delta:
            reasons.append(f"delta {delta:.2f} >= {a.roll_delta:.2f}")
        print(f"    Why: {'; '.join(reasons)}. Residual ask ${buyback:.2f} is above the roll thresholds.")
        if thu_val is not None:
            print(f"    Estimated Thursday value (Black-Scholes, {thu_days} fewer day(s), same spot & IV): "
                  f"${thu_val:.2f}/share vs ${buyback:.2f} now → about ${buyback - thu_val:.2f}/share "
                  f"({money((buyback - thu_val) * mult)}) of time-value decay by waiting.")
        record = None
    elif near and not early:
        print(f"  RECOMMENDATION: RE-EVALUATE TODAY ({day.capitalize()}): near the strike, and Thursday has arrived "
              f"or passed. Compare buyback ${buyback:.2f} with the next-week premium.")
        roll_numbers(nxt_target, "Next-week call to sell (sell-to-open)")
        roll_numbers(nxt_same, "Next-week call, same strike")
    else:
        print(f"  RECOMMENDATION: COMPARE rolling now vs Thursday — far OTM but residual ${buyback:.2f} is above the "
              f"roll thresholds (${a.roll_threshold:.2f}"
              + (f" / {a.roll_pct * 100:.0f}% of premium" if sell_prem else "") + ").")
        if thu_val is not None and early:
            saving = (buyback - thu_val) * mult
            print(f"    Buy back now: ~${buyback:.2f}. Estimated Thursday: ~${thu_val:.2f} "
                  f"(Black-Scholes, {thu_days} fewer day(s), same spot & IV). Waiting saves about {money(saving)}.")
            if nxt_target is not None:
                m = mid_price(nxt_target) or 0
                print(f"    Net roll now: {money((m - buyback) * mult)}; estimated net roll Thursday (next-week price "
                      f"unchanged at ${m:.2f}): {money((m - thu_val) * mult)}.")
        elif not early:
            print(f"    Decision day is {day.capitalize()}: no Thursday left to wait for this week.")
        roll_numbers(nxt_target, "Next-week call to sell (sell-to-open)")

    stop_loss_check(a, K, expiry, spot, buyback, delta, sell_prem, sell_spot, C, today_et, momentum,
                    nxt, nxt_same, nxt_target, next_calls, leap_mode)

    if momentum is not None:
        lab = momentum['label']
        if lab in ('Greed', 'Extreme Greed'):
            print(f"  Momentum context: {momentum['score']:.0f} ({lab}) — upward momentum raises the chance of reaching "
                  f"the strike; this reinforces waiting for time decay only if still OTM, and favors rolling up-and-out "
                  f"to a higher strike if ITM.")
        elif lab in ('Fear', 'Extreme Fear'):
            print(f"  Momentum context: {momentum['score']:.0f} ({lab}) — weak momentum lowers called-away risk; "
                  f"favorable for keeping or re-selling short calls.")
        else:
            print(f"  Momentum context: {momentum['score']:.0f} ({lab}).")

    if record is None and nxt_target is not None:
        record = nxt_target
    if record is not None and nxt:
        entry = {'ticker': tk, 'strike': record['strike'], 'expiry': str(nxt['date']), 'contracts': C,
                 'sell_date': str(today_et), 'sell_spot': round(spot, 2),
                 'sell_premium': round(mid_price(record) or 0, 2)}
        print("  Ready-to-paste positions.json entry for the suggested next-week call "
              "(sell_spot/sell_premium = today's spot and mid):")
        print("    " + json.dumps(entry))
        return entry
    return None



def stop_loss_check(a, K, expiry, spot, buyback, delta, sell_prem, sell_spot, C, today_et, momentum,
                    nxt, nxt_same, nxt_target, next_calls, leap_mode=False):
    """Stop-loss status for the open short call: OK / WATCH / STOP, with confirmations."""
    if not a.stop_pct or not sell_prem or float(sell_prem) <= 0:
        if a.stop_pct and not sell_prem:
            print("  Stop-loss check: skipped (no original premium; give --sell-premium or sell_premium in positions.json).")
        return
    sp = float(sell_prem)
    mult = 100 * C
    ratio = buyback / sp * 100
    level_hit = ratio >= a.stop_pct
    ref_price = spot
    price_note = "live/last Yahoo price"
    sma5 = None
    if momentum:
        sma5 = momentum.get('sma5')
        if momentum.get('last_close'):
            ref_price = momentum['last_close']
            price_note = "last daily close from Yahoo chart history (may be today's bar if the session is open)"
    breakeven = K + sp
    conf_price = ref_price > breakeven or (delta is not None and delta >= a.stop_delta)
    mom_greed = momentum is not None and momentum['score'] >= 60
    above_sma5 = sma5 is not None and ref_price > sma5
    conf_trend = mom_greed or above_sma5
    dte = (expiry - today_et).days

    print(f"  Stop-loss check (stop level {a.stop_pct:.0f}% of original premium):")
    print(f"    Buyback ask ${buyback:.2f} = {ratio:.0f}% of original premium ${sp:.2f} → "
          f"{'at/above' if level_hit else 'below'} the stop level")
    print(f"    Confirmation A (price/delta): price ${ref_price:.2f} vs breakeven K+premium ${breakeven:.2f}"
          + (f", delta {delta:.2f} vs {a.stop_delta:.2f}" if delta is not None else "")
          + f" → {'met' if conf_price else 'not met'}  [{price_note}]")
    trend_bits = []
    if momentum is not None:
        trend_bits.append(f"momentum {momentum['score']:.0f} ({momentum['label']})")
    if sma5 is not None:
        trend_bits.append(f"5-day SMA ${sma5:.2f}")
    print(f"    Confirmation B (trend): {', '.join(trend_bits) if trend_bits else 'n/a'} → {'met' if conf_trend else 'not met'}"
          + ("" if momentum is not None else "  [momentum disabled]"))
    decay_note = dte <= 2 and spot < K
    if decay_note and level_hit:
        print(f"    Days to expiry {dte}, spot below strike: remaining time value usually decays → lean WATCH.")

    if not level_hit:
        status = "OK"
    elif conf_price and conf_trend and not decay_note:
        status = "STOP"
    else:
        status = "WATCH"
    desc = {'OK': "no action; buyback cost is below the stop level",
            'WATCH': "stop level reached but confirmations are incomplete (or little time left); don't buy back on a spike alone",
            'STOP': "stop level reached and confirmed by price/delta and trend"}[status]
    print(f"    STOP-LOSS STATUS: {status} — {desc}")

    if status == 'STOP' or (status == 'WATCH' and level_hit):
        print("    Alternatives side by side:")
        call_pl = (sp - buyback) * mult
        long_lbl = "long LEAP" if leap_mode else "shares"
        share_gain = (spot - float(sell_spot)) * mult if sell_spot else None
        comb = call_pl + share_gain if share_gain is not None else None
        print(f"      (a) Buy back at ask ${buyback:.2f}: call P/L {money(call_pl)}"
              + (f"; {long_lbl} P/L since sale {money(share_gain)}"
                 + (" (approx.: intrinsic change, LEAP time value not revalued)" if leap_mode else "")
                 + f"; combined {money(comb)}" if share_gain is not None else
                 f" (give --sell-spot to see {long_lbl} gain and combined P/L)"))
        ups = []
        for c in next_calls:
            if c['strike'] > K and c['strike'] > spot:
                m = mid_price(c)
                if m is None:
                    continue
                net = m - buyback
                ups.append((c['strike'], m, net))
        credit_rolls = [u for u in ups if u[2] >= -0.005]
        pick = min(credit_rolls, key=lambda u: u[0]) if credit_rolls else (max(ups, key=lambda u: u[2]) if ups else None)
        if pick and nxt:
            print(f"      (b) Roll up-and-out: buy back ${buyback:.2f}, sell {nxt['date']:%a %b %d} ${pick[0]:g} call at ~${pick[1]:.2f} "
                  f"→ net {'credit' if pick[2] >= 0 else 'debit'} ${abs(pick[2]):.2f}/share ({money(pick[2] * mult)})")
        else:
            print("      (b) Roll up-and-out: no higher-strike next-week call found")
        called = (K - float(sell_spot)) * mult + sp * mult if sell_spot else None
        if leap_mode:
            print(f"      (c) Let the short call be assigned at ${K:g} (exercise the LEAP): "
                  + (f"long-leg value from ${float(sell_spot):.2f} to ${K:g} plus premium ${sp:.2f} → combined {money(called)}"
                     if sell_spot else f"long leg settled at ${K:g}, premium ${sp:.2f} kept"))
        else:
            print(f"      (c) Let shares be called away at ${K:g}: "
                  + (f"share gain ${K:g} − ${float(sell_spot):.2f} plus premium ${sp:.2f} → combined {money(called)}"
                     if sell_spot else f"shares sold at ${K:g}, premium ${sp:.2f} kept"))
        long_itm_ok = bool(sell_spot) and K + sp > float(sell_spot)
        if long_itm_ok and not leap_mode:
            print(f"    Note: you own the shares, and at the cap the combined position is still up "
                  f"{money(called)} vs the sell-time stock price (${float(sell_spot):.2f}). The stop mainly protects "
                  "against capped upside / locking in, not against a cash loss on the position.")
        elif long_itm_ok:
            print(f"    Note: the long LEAP still covers the short call, and at the cap the combined position is up "
                  f"{money(called)} vs the sell-time price (approx., intrinsic). The stop mainly protects against capped upside.")

def main():
    a = parse_args()
    today = dt.datetime.now(UTC).date()
    now_et = dt.datetime.now(ET)
    today_et = now_et.date()

    s = new_session()
    try:
        crumb = get_crumb(s)
        print("Fetching base option chain...")
        base = fetch_chain(s, a.ticker, crumb)
    except YahooError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    spot = (base.get('quote') or {}).get('regularMarketPrice')
    if not spot:
        print(f"ERROR: no spot price returned for {a.ticker}.", file=sys.stderr)
        return 1
    print(f"{a.ticker} spot fetched: ${spot:.2f}")
    print(f"Contracts: {a.contracts} (= {100 * a.contracts:,} shares)\n")

    exp_dates = sorted(base.get('expirationDates') or [])
    for d in exp_dates:
        print(exp_date(d).strftime('%b-%d-%Y '), end="")
    print()
    if not exp_dates:
        print("Option chain not on Yahoo.\n")
        return 0
    print(f"Found {len(exp_dates)} expiration dates.\n")
    print(f"Quote checks: bid & ask > 0; spread/mid <= {a.max_spread * 100:.0f}% (or spread <= ${a.max_abs_spread:.2f}); "
          f"last trade within {a.max_trade_age} trading days; open interest + volume >= {a.min_open_interest}; "
          f"strike window ±{a.strike_window * 100:.0f}% of spot; short legs <= {a.term_ratio:g}x the lowest later-expiration mid at the same strike.\n")

    momentum = None
    momentum_bump = 0.0
    if a.momentum:
        try:
            momentum = momentum_score(s, a.ticker, crumb, exp_dates, spot, today_et, now_et)
            momentum_bump, _ = print_momentum(momentum, a)
        except (YahooError, ValueError, KeyError, ZeroDivisionError) as e:
            print(f"Momentum score unavailable: {e}\n")

    # ---------------- long side: shares (covered call, default) or LEAP (--leap) ----------------
    leap_mode = a.leap
    leap_info = None
    mult = 100 * a.contracts
    if leap_mode:
        start = dt.datetime(a.leapyear, a.leapmonth, 1, tzinfo=UTC).timestamp()
        if a.leapmonth == 12:
            end = dt.datetime(a.leapyear + 1, 1, 1, tzinfo=UTC).timestamp()
        else:
            end = dt.datetime(a.leapyear, a.leapmonth + 1, 1, tzinfo=UTC).timestamp()
        print(f"Mode: LEAP diagonal. Selecting and fetching {a.leapyear} month {a.leapmonth} LEAP (ITM {a.itmleap} call)")
        leap_unix = next((u for u in exp_dates if start <= u < end), None)
        if leap_unix is None:
            leap_unix = max(exp_dates)
            print(f"  No expiration in {a.leapyear}-{a.leapmonth:02d}; using latest available {exp_date(leap_unix)}.")
        try:
            leap = fetch_chain(s, a.ticker, crumb, leap_unix)
        except YahooError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        leap_dt = exp_date(leap_unix).strftime('%b %Y')
        calls = calls_of(leap)
        if not calls:
            print(f"ERROR: no calls listed for the {leap_dt} expiration.", file=sys.stderr)
            return 1
        leap_target = spot * a.itmleap
        leap_call, leap_skipped, _ = select_contract(calls, leap_target, spot, a, today_et, otm=False)
        for c, reasons in leap_skipped:
            print(f"  Skipped LEAP {fmt_contract(c)}: {'; '.join(reasons)}")
        if leap_call is None:
            print(f"ERROR: no LEAP strike within ±{a.strike_window * 100:.0f}% of spot from the ${leap_target:.2f} target "
                  f"has a trustworthy quote.", file=sys.stderr)
            return 1
        if leap_skipped:
            print(f"  Replacement LEAP: {fmt_contract(leap_call)}")
        leap_mid = mid_price(leap_call)
        leap_ask = bid_ask(leap_call)[1]
        cost = leap_mid * mult
        cost_cons = leap_ask * mult  # buying the LEAP: pay the ask
        leap_T = years_between(now_et, expiry_moment(exp_date(leap_unix)))
        l_iv, l_src = contract_iv(leap_call, spot, leap_T, a.rate)
        leap_info = {'K': leap_call['strike'], 'T': leap_T, 'iv': l_iv or 0.0,
                     'model_now': bs_call(spot, leap_call['strike'], leap_T, a.rate, l_iv or 0.0)}
        print(f"LEAP selected: {leap_dt} ${leap_call['strike']:g} call (target ${leap_target:.2f})")
        print(f"  Bid/Ask: ${bid_ask(leap_call)[0]:.2f}/${leap_ask:.2f} → Mid ${leap_mid:.2f}")
        print(f"  LEAP IV used for repricing: {(l_iv or 0) * 100:.1f}% ({l_src}); model value now ${leap_info['model_now']:.2f}")
        print(f"  Total cost: {money(cost)} at mid; {money(cost_cons)} at ask\n")
    else:
        cost = spot * mult
        cost_cons = cost
        print(f"Mode: covered call on {100 * a.contracts:,} owned shares (use --leap for the LEAP diagonal).")
        print(f"  Share cost basis at spot: {money(cost)}\n")

    # ---------------- schedule ----------------
    legs_plan, skipped_plan = plan_legs(exp_dates, today_et, a.sell_day, a.weeks)
    day_name = 'Wednesday' if a.sell_day == 'wed' else 'Thursday'
    print(f"Schedule: short calls expire on Friday (or Thursday in a holiday-shortened week) and are sold on the "
          f"{day_name} of the prior week.")
    for w in skipped_plan:
        print(f"  Skipped expiration {w['date']:%a %b %d, %Y}: its sell date {w['sell']:%a %b %d} is before today.")
    if not legs_plan:
        print("No upcoming Friday expirations found.")
        return 0
    print(f"  {'Leg':>3}  {'Expiration':<42}  {'Sell on':<16}  {'Days sell→expiry':>16}  {'Days now→expiry':>15}")
    holiday_seen = False
    for i, w in enumerate(legs_plan, 1):
        exp_txt = f"{w['date']:%a %b %d, %Y}" + (" (holiday-shortened week)" if w['holiday_thu'] else "")
        holiday_seen |= w['holiday_thu']
        print(f"  {i:>3}  {exp_txt:<42}  {w['sell']:%a %b %d, %Y}  "
              f"{(w['date'] - w['sell']).days:>16}  {years_between(now_et, expiry_moment(w['date'])) * 365:>15.1f}")
    if holiday_seen:
        print("  (holiday-shortened week: Yahoo lists a Thursday expiration because Friday is a market holiday)")
    print("  Premiums: leg 1 uses a live quote. Later legs are Black-Scholes estimates at their own sell time "
          "(days sell→expiry, today's spot and IV), because today's quote for those expirations has weeks to expiry.\n")

    # ---------------- fetch chains (legs + later weekly expirations for the term-structure check) ----------------
    all_weekly = [w for w in weekly_expirations(exp_dates) if w['date'] >= today_et]
    last_leg_date = legs_plan[-1]['date']
    later_weekly = [w for w in all_weekly if w['date'] > last_leg_date][:2]
    fetch_list = legs_plan + later_weekly
    chains = {}
    for w in fetch_list:
        try:
            chains[w['unix']] = calls_of(fetch_chain(s, a.ticker, crumb, w['unix']))
        except YahooError as e:
            chains[w['unix']] = None
            print(f"  Could not fetch expiration {w['date']}: {e}")

    otm_factor = a.weeklyotm + (momentum_bump if a.momentum_adjust else 0.0)
    short_target = spot * otm_factor
    if a.momentum_adjust and momentum_bump:
        print(f"Momentum adjustment applied: short-leg target uses {otm_factor:.2f} × spot instead of {a.weeklyotm:.2f}.")
    elif momentum_bump:
        print(f"Momentum suggestion: consider short-leg strikes around {a.weeklyotm + momentum_bump:.2f} × spot "
              f"(${spot * (a.weeklyotm + momentum_bump):.2f}) instead of {a.weeklyotm:.2f} × spot, or skip a week "
              f"(use --momentum-adjust to apply).\n")
    total_mid = total_bid = 0.0
    selected = []
    live_mid = live_bid = live_iv = live_strike = None
    print(f"Weekly short legs ({a.weeklyotm} OTM calls, target strike ${short_target:.2f}):")
    for i, w in enumerate(legs_plan, 1):
        u = w['unix']
        exp_dt = f"{w['date']:%a %b %d, %Y}" + (" (holiday-shortened week)" if w['holiday_thu'] else "")
        print(f"  Leg {i}: expiration {exp_dt}, sell on {w['sell']:%a %b %d, %Y}")
        calls = chains.get(u)
        if not calls:
            print(f"    No calls listed; leg excluded from totals")
            continue
        later = [(x['date'], chains[x['unix']]) for x in fetch_list if x['unix'] > u and chains.get(x['unix'])]
        T_now = years_between(now_et, expiry_moment(w['date']))
        hold_days = (w['date'] - w['sell']).days
        T_hold = hold_days / 365.0
        is_live_leg = not selected  # the first included leg is the one sold this week: live quote
        if is_live_leg:
            chosen, skipped, nearest = select_contract(calls, short_target, spot, a, today_et, otm=True,
                                                       later_chains=later)
            for c, reasons in skipped:
                print(f"    Skipped {fmt_contract(c)}: {'; '.join(reasons)}")
            if chosen is None:
                print(f"    No trustworthy OTM strike within ±{a.strike_window * 100:.0f}% of spot "
                      f"from the target; leg excluded from totals")
                continue
            if skipped and nearest is not None and nearest is not chosen:
                print(f"    Replacement: {fmt_contract(chosen)}")
            mid = mid_price(chosen)
            bid = bid_ask(chosen)[0]
            iv, iv_src = contract_iv(chosen, spot, T_now, a.rate)
            live_mid, live_bid, live_iv, live_strike = mid, bid, iv, chosen['strike']
            src_label = "live quote"
        else:
            # Later legs: today's quote for that expiration has 2-6 weeks to expiry, far more than the
            # ~9 days the call will actually have when it is sold. Price it with Black-Scholes at the
            # sell-time horizon instead.
            chosen = nearest_listed_otm(calls, short_target, spot)
            if chosen is None:
                print("    No listed OTM strike; leg excluded from totals")
                continue
            iv_leg, iv_leg_src = contract_iv(chosen, spot, T_now, a.rate)
            cands = [(v, lab) for v, lab in ((iv_leg, f"this expiration's chain IV at ${chosen['strike']:g}, {iv_leg_src}"),
                                             (live_iv, f"leg 1 ${live_strike:g} IV")) if v]
            if not cands:
                print("    No usable IV for a sell-time estimate; leg excluded from totals")
                continue
            iv, iv_pick = min(cands, key=lambda x: x[0])
            iv_src = "conservative: " + iv_pick if len(cands) == 2 else iv_pick
            mid = bs_call(spot, chosen['strike'], T_hold, a.rate, iv)
            haircut = (live_bid / live_mid) if (live_mid and live_bid) else 1.0
            bid = mid * haircut
            src_label = "estimated at sell time (today's spot/IV)"
        credit = mid * mult
        credit_bid = bid * mult
        total_mid += credit
        total_bid += credit_bid
        leg = {'date': w['date'], 'sell': w['sell'], 'strike': chosen['strike'], 'mid': mid, 'bid': bid,
               'iv': iv, 'iv_src': iv_src, 'credit': credit, 'holiday_thu': w['holiday_thu'],
               'T_hold': T_hold, 'hold_days': hold_days, 'price_source': src_label, 'live_leg': is_live_leg}
        leg['outcomes'] = leg_outcomes(leg, spot, a, now_et, leap_info)
        leg['leap_info'] = leap_info
        selected.append(leg)
        if is_live_leg:
            print(f"    Selected ${chosen['strike']:g} call @ mid ${mid:.2f} / bid ${bid:.2f} "
                  f"(credit {money(credit)} mid, {money(credit_bid)} bid)  [{src_label}]")
            model_sell = bs_call(spot, chosen['strike'], T_hold, a.rate, iv) if iv else None
            if model_sell is not None:
                dev = (model_sell / mid - 1) * 100 if mid else 0
                print(f"    Model check: Black-Scholes at the sell-time horizon ({hold_days} days sell→expiry, "
                      f"IV {iv * 100:.1f}%) = ${model_sell:.2f} vs live mid ${mid:.2f} ({dev:+.0f}%)")
        else:
            ivs_txt = []
            if iv_leg:
                ivs_txt.append(f"this expiration's chain {iv_leg * 100:.1f}%")
            if live_iv:
                ivs_txt.append(f"leg 1 {live_iv * 100:.1f}%")
            print(f"    Strike ${chosen['strike']:g} (listed strike nearest {a.weeklyotm} × spot = ${short_target:.2f})")
            print(f"    Premium {src_label}: Black-Scholes ${mid:.2f} with {hold_days} days sell→expiry "
                  f"(today's quote for this expiration has {T_now * 365:.0f} days to expiry); "
                  f"IV {iv * 100:.1f}% [{iv_src}] (candidates: {', '.join(ivs_txt)})")
            print(f"    Income: {money(credit)} mid, {money(credit_bid)} bid-equivalent "
                  f"(bid/mid ratio of the leg 1 live quote)")
            if live_mid:
                dev = (mid / live_mid - 1) * 100
                flag = "  ** WARNING: deviates more than 50% from the live near-term quote **" if abs(dev) > 50 else ""
                print(f"    Sanity check: estimate ${mid:.2f} vs live mid ${live_mid:.2f} of the near-term "
                      f"{selected[0]['date']:%b %d} ${live_strike:g} call ({dev:+.0f}%){flag}")
        print_leg_outcomes(i, leg, leg['outcomes'], spot, a, leap_mode)
        print()

    # ---------------- totals and summary ----------------
    basis = "LEAP cost" if leap_mode else "share cost"
    if selected:
        print(f"Weekly income ({a.contracts} contracts, if the short call expires worthless):")
        print(f"  {'Leg':>3}  {'Sell on':<12} {'Expires':<12} {'Strike':>7} {'Days':>4}  {'Premium/sh':>10}  "
              f"{'Income (mid)':>12}  {'Income (bid)':>12}  Source")
        for i, leg in enumerate(selected, 1):
            print(f"  {i:>3}  {leg['sell']:%a %b %d}  {leg['date']:%a %b %d} {leg['strike']:>7g} {leg['hold_days']:>4}  "
                  f"{leg['mid']:>10.2f}  {money(leg['credit']):>12}  {money(leg['bid'] * mult):>12}  {leg['price_source']}")
        n = len(selected)
        avg_mid = total_mid / n
        avg_bid = total_bid / n
        print(f"  Average weekly income: {money(avg_mid)} mid, {money(avg_bid)} bid-equivalent "
              f"({a.contracts} contracts)")
        print()
    print(f"Weeks included: {len(selected)} of {len(legs_plan)}")
    print(f"Total estimated income if every short call expires worthless (mid): {money(total_mid)}")
    print(f"Total estimated income if every short call expires worthless (conservative, sell at bid): {money(total_bid)}")
    if cost > 0:
        print(f"Estimated return on {basis} (mid): {total_mid / cost * 100:.1f}% (if all expire worthless)")
    if cost_cons > 0 and leap_mode:
        print(f"Estimated return on LEAP cost (conservative, bid income / ask cost): "
              f"{total_bid / cost_cons * 100:.1f}% (if all expire worthless)")

    if selected:
        print(f"\nSummary of outcome probabilities per leg (risk-neutral lognormal, IV from each leg's mid, "
              f"time = sell → expiry for each leg, r {a.rate * 100:.1f}%):")
        z3 = zone_label(3, leap_mode)
        print(f"  {'Leg':>3}  {'Sell on':<12} {'Expires':<12} {'Strike':>7} {'Prem':>6} {'Breakeven':>9} "
              f"{'Z1 worthless':>12} {'Z2 partial':>10} {'Z3 ' + ('loss' if leap_mode else 'called'):>10} "
              f"{'1σ move':>8} {'RN EV short':>11}")
        for i, leg in enumerate(selected, 1):
            o = leg['outcomes']
            mv = f"±{o['move'] / spot * 100:.1f}%" if o['move'] else "n/a"
            ev = money(o['ev_short']) if o['ev_short'] is not None else "n/a"
            print(f"  {i:>3}  {leg['sell']:%a %b %d}  {leg['date']:%a %b %d} {leg['strike']:>7g} {leg['mid']:>6.2f} "
                  f"{o['breakeven']:>9.2f} {o['probs'][0] * 100:>11.1f}% {o['probs'][1] * 100:>9.1f}% "
                  f"{o['probs'][2] * 100:>9.1f}% {mv:>8} {ev:>11}")
        avg = [sum(l['outcomes']['probs'][k] for l in selected) / len(selected) for k in range(3)]
        evs = [l['outcomes']['ev_short'] for l in selected if l['outcomes']['ev_short'] is not None]
        print(f"  Average probability: Zone 1 worthless {avg[0] * 100:.1f}%, Zone 2 partial {avg[1] * 100:.1f}%, "
              f"Zone 3 {z3.lower()} {avg[2] * 100:.1f}%")
        if evs:
            print(f"  Sum of risk-neutral expected short-leg P/L: {money(sum(evs))} "
                  f"(vs {money(total_mid)} if all expire worthless)")
        if not leap_mode:
            print("  Zone 3 in covered-call mode: the shares are called away at K. You keep the premium plus the gain up to K, "
                  "but give up any rise above K (opportunity cost vs just holding the shares = short-leg P/L).")

    if a.chart and selected:
        try:
            paths = make_charts(selected, spot, a, leap_mode, a.output_dir)
            for p in paths:
                print(f"Chart saved: {p}")
        except ImportError:
            print("Charts skipped: matplotlib is not installed (pip install -r requirements.txt).")

    # ---------------- roll recommendation ----------------
    positions = load_positions(a)
    new_entries = []
    for pos in positions:
        if pos.get('ticker', a.ticker).upper() != a.ticker.upper():
            continue
        try:
            entry = roll_recommendation(pos, s, crumb, exp_dates, spot, a, today_et, now_et, leap_mode, momentum)
        except (YahooError, ValueError, KeyError) as e:
            print(f"  Roll check failed: {e}")
            entry = None
        if entry:
            new_entries.append(entry)
    if a.record and new_entries:
        path = a.positions or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'positions.json')
        data = {'positions': []}
        if os.path.exists(path):
            with open(path) as f:
                data = json.load(f)
            if isinstance(data, list):
                data = {'positions': data}
        data.setdefault('positions', []).extend(new_entries)
        with open(path, 'w') as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        print(f"Recorded {len(new_entries)} new position(s) in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
