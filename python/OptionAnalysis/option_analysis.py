"""OptionAnalysis: LEAP diagonal / poor-man's covered call income estimate from Yahoo Finance.

Fetches the option chain for a ticker, picks a long ITM LEAP call in a target month,
and estimates the income from selling the next 5 short-dated OTM calls against it.

Only contracts with trustworthy quotes are used. Candidates are ranked by distance from the
target strike; the closest one that passes the quote checks (and, for short legs, a
term-structure check against later expirations) is selected. A week with no trustworthy
strike near the target is excluded from the totals.

Data source: Yahoo's v7 options endpoint with the cookie + crumb flow (direct requests).
"""
import argparse
import datetime as dt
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
    return f"${x:,.0f}"


def main():
    a = parse_args()
    today = dt.datetime.now(UTC).date()
    today_et = dt.datetime.now(ET).date()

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

    # ---------------- LEAP ----------------
    start = dt.datetime(a.leapyear, a.leapmonth, 1, tzinfo=UTC).timestamp()
    if a.leapmonth == 12:
        end = dt.datetime(a.leapyear + 1, 1, 1, tzinfo=UTC).timestamp()
    else:
        end = dt.datetime(a.leapyear, a.leapmonth + 1, 1, tzinfo=UTC).timestamp()
    print(f"Selecting and fetching {a.leapyear} month {a.leapmonth} LEAP (ITM {a.itmleap} call)")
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
    leap_call, leap_skipped, leap_nearest = select_contract(calls, leap_target, spot, a, today_et, otm=False)
    print(f"Calculate for {a.contracts} contracts.")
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
    cost = leap_mid * 100 * a.contracts
    cost_cons = leap_ask * 100 * a.contracts  # buying the LEAP: pay the ask

    print(f"LEAP selected: {leap_dt} ${leap_call['strike']:g} call (target ${leap_target:.2f})")
    print(f"  Bid/Ask: ${bid_ask(leap_call)[0]:.2f}/${leap_ask:.2f} → Mid ${leap_mid:.2f}")
    print(f"  Total cost: {money(cost)} at mid; {money(cost_cons)} at ask\n")

    # ---------------- short legs ----------------
    upcoming = [u for u in exp_dates if exp_date(u) >= today]
    legs = upcoming[:a.weeks]
    refs = upcoming[:a.weeks + 2]  # a couple of later expirations for the term-structure check
    chains = {}
    for u in refs:
        try:
            chains[u] = calls_of(fetch_chain(s, a.ticker, crumb, u))
        except YahooError as e:
            chains[u] = None
            print(f"  Could not fetch expiration {exp_date(u)}: {e}")

    short_target = spot * a.weeklyotm
    total_mid = total_bid = 0.0
    included = 0
    print(f"Fetching weekly short legs ({a.weeklyotm} OTM calls, target strike ${short_target:.2f}):")
    for i, u in enumerate(legs, 1):
        exp_dt = exp_date(u).strftime('%b %d, %Y')
        sell_dt = (exp_date(u) - dt.timedelta(days=1)).strftime('%b %d, %Y')
        print(f"  Fetching chain for expiration {exp_dt}...")
        calls = chains.get(u)
        if not calls:
            print(f"  Week {i}: {exp_dt} no calls listed; week excluded from totals")
            continue
        later = [(exp_date(v), chains[v]) for v in refs if v > u and chains.get(v)]
        chosen, skipped, nearest = select_contract(calls, short_target, spot, a, today_et, otm=True,
                                                   later_chains=later)
        for c, reasons in skipped:
            print(f"    Skipped {fmt_contract(c)}: {'; '.join(reasons)}")
        if chosen is None:
            print(f"  Week {i}: {exp_dt} no trustworthy OTM strike within ±{a.strike_window * 100:.0f}% of spot "
                  f"from the target; week excluded from totals")
            continue
        if skipped and nearest is not None and nearest is not chosen:
            print(f"    Replacement: {fmt_contract(chosen)}")
        mid = mid_price(chosen)
        bid = bid_ask(chosen)[0]
        credit = mid * 100 * a.contracts
        credit_bid = bid * 100 * a.contracts
        total_mid += credit
        total_bid += credit_bid
        included += 1
        print(f"  Week {i}: {exp_dt} ${chosen['strike']:g} call @ mid ${mid:.2f} / bid ${bid:.2f} "
              f"(credit {money(credit)} mid, {money(credit_bid)} bid)")
        print(f"    Sell on: {sell_dt}")

    print(f"\nWeeks included: {included} of {len(legs)}")
    print(f"Total estimated income (mid): {money(total_mid)}")
    print(f"Total estimated income (conservative, sell at bid): {money(total_bid)}")
    if cost > 0:
        print(f"Estimated return on LEAP cost (mid / mid): {total_mid / cost * 100:.1f}% (if all expire worthless)")
    if cost_cons > 0:
        print(f"Estimated return on LEAP cost (conservative, bid income / ask cost): "
              f"{total_bid / cost_cons * 100:.1f}% (if all expire worthless)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
