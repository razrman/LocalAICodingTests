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
import math
import os
import sys
from zoneinfo import ZoneInfo

import requests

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


def parse_args():
    p = argparse.ArgumentParser(description="Estimate short-call income against a long LEAP call (Yahoo Finance data).")
    p.add_argument('--ticker', default=ticker)
    p.add_argument('--itmleap', type=float, default=itmleap, help="LEAP strike as a fraction of spot (0.8 = 20%% ITM)")
    p.add_argument('--weeklyotm', type=float, default=weeklyotm, help="short-call strike as a fraction of spot (1.04 = 4%% OTM)")
    p.add_argument('--leapyear', type=int, default=leapyear)
    p.add_argument('--leapmonth', type=int, default=leapmonth, choices=range(1, 13))
    p.add_argument('--contracts', type=int, default=contracts)
    g = p.add_argument_group('quote quality checks')
    g.add_argument('--max-spread', type=float, default=0.15,
                   help="max (ask - bid) / mid, e.g. 0.15 = 15%% (default 0.15)")
    g.add_argument('--max-abs-spread', type=float, default=0.10,
                   help="a spread this small in dollars always passes the spread check, for cheap OTM calls (default 0.10)")
    g.add_argument('--max-trade-age', type=int, default=2,
                   help="max trading days (weekdays) since the contract last traded (default 2)")
    g.add_argument('--min-open-interest', type=int, default=10,
                   help="min open interest + today's volume (default 10; 0 disables)")
    g.add_argument('--strike-window', type=float, default=0.05,
                   help="candidate strikes must be within this fraction of spot from the target strike (default 0.05)")
    g.add_argument('--term-ratio', type=float, default=1.5,
                   help="a short leg is stale if its mid exceeds this multiple of the lowest later-expiration mid "
                        "at the same strike (default 1.5)")
    g.add_argument('--weeks', type=int, default=5, help="number of short-leg expirations (default 5)")
    o = p.add_argument_group('position, schedule and outcomes')
    o.add_argument('--leap', action='store_true',
                   help="LEAP diagonal mode: long ITM LEAP instead of owned shares (default off = covered call on shares)")
    o.add_argument('--sell-day', choices=['wed', 'thu'], default='wed',
                   help="day of the prior week on which each Friday-expiration short call is sold (default wed)")
    o.add_argument('--rate', type=float, default=0.04, help="risk-free rate for the lognormal/Black-Scholes model (default 0.04)")
    o.add_argument('--chart', action=argparse.BooleanOptionalAction, default=True,
                   help="save payoff chart PNGs to the output folder (default on; --no-chart disables)")
    o.add_argument('--output-dir', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output'),
                   help="folder for chart PNGs (default ./output next to the script)")
    return p.parse_args()


def exp_date(unix):
    """Yahoo expiration timestamps are midnight UTC of the expiration day.
    Use UTC so the printed date matches the contract (local time shows the day before)."""
    return dt.datetime.fromtimestamp(unix, UTC).date()


def new_session():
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
    T = years_between(now_et, expiry_moment(leg['date']))
    sigma = leg['iv']
    be = K + P
    p1 = prob_below(K, spot, T, a.rate, sigma)
    p12 = prob_below(be, spot, T, a.rate, sigma)
    probs = [p1, max(0.0, p12 - p1), max(0.0, 1.0 - p12)]
    move = spot * sigma * math.sqrt(T) if sigma else None
    out = {'K': K, 'P': P, 'breakeven': be, 'T': T, 'sigma': sigma, 'probs': probs, 'move': move,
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
            lv = bs_call(price, leap_info['K'], max(leap_info['T'] - T, 0), a.rate, leap_info['iv']) * mult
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
              f"   [IV {iv_txt}, {days:.1f} days now→expiry, r {a.rate * 100:.1f}%, risk-neutral lognormal]")
    if o['ev_short'] is not None:
        print(f"      Risk-neutral expected short-leg P/L: {money(o['ev_short'])} "
              f"(≈0 by construction: the premium is roughly the risk-neutral expected payoff)")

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
                     (bs_call(x, li['K'], max(li['T'] - o['T'], 0), a.rate, li['iv']) - li['model_now']) * mult) / 1000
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
                      f"${leg['strike']:g} call, {a.contracts} contracts")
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
                 f"Leg {j + 1}: sell {leg['sell']:%b %d} → exp {leg['date']:%b %d} ${leg['strike']:g}c")
        for j in range(n, rows * cols):
            axes[j // cols][j % cols].axis('off')
        fig.suptitle(f"{a.ticker} {mode}: outcome zones for each short leg", fontsize=11)
        fig.tight_layout()
        p = os.path.join(outdir, f'payoff_all_legs_{suffix}.png')
        fig.savefig(p, dpi=120)
        plt.close(fig)
        paths.append(p)
    return paths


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
    print(f"{a.ticker} spot fetched: ${spot:.2f}\n")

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

    # ---------------- long side: shares (covered call, default) or LEAP (--leap) ----------------
    leap_mode = a.leap
    leap_info = None
    mult = 100 * a.contracts
    print(f"Calculate for {a.contracts} contracts.")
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
    print("  Note: all premiums are TODAY's quotes. For legs sold on a future date, today's quote for that expiration "
          "is an approximation of the premium you will get then.\n")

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

    short_target = spot * a.weeklyotm
    total_mid = total_bid = 0.0
    selected = []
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
        credit = mid * mult
        credit_bid = bid * mult
        total_mid += credit
        total_bid += credit_bid
        T = years_between(now_et, expiry_moment(w['date']))
        iv, iv_src = contract_iv(chosen, spot, T, a.rate)
        leg = {'date': w['date'], 'sell': w['sell'], 'strike': chosen['strike'], 'mid': mid, 'bid': bid,
               'iv': iv, 'iv_src': iv_src, 'credit': credit, 'holiday_thu': w['holiday_thu']}
        leg['outcomes'] = leg_outcomes(leg, spot, a, now_et, leap_info)
        leg['leap_info'] = leap_info
        selected.append(leg)
        print(f"    Selected ${chosen['strike']:g} call @ mid ${mid:.2f} / bid ${bid:.2f} "
              f"(credit {money(credit)} mid, {money(credit_bid)} bid)")
        print_leg_outcomes(i, leg, leg['outcomes'], spot, a, leap_mode)
        print()

    # ---------------- totals and summary ----------------
    basis = "LEAP cost" if leap_mode else "share cost"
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
              f"time = now → expiry, r {a.rate * 100:.1f}%):")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
