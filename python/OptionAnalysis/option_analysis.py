"""OptionAnalysis: LEAP diagonal / poor-man's covered call income estimate from Yahoo Finance.

Fetches the option chain for a ticker, picks a long ITM LEAP call in a target month,
and estimates the income from selling the next 5 short-dated OTM calls against it.

Data source: Yahoo's v7 options endpoint with the cookie + crumb flow (direct requests).
"""
import argparse
import datetime as dt
import sys

import requests

# ---- Parameters (defaults; override on the command line, e.g. --ticker AAPL --leapmonth 12) ----
ticker = "TSLA"
itmleap = .8
weeklyotm = 1.04
leapyear = 2028
leapmonth = 1
contracts = 5

UTC = dt.timezone.utc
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


def mid_price(opt):
    """Mid of bid/ask when both are present and non-zero, otherwise lastPrice."""
    bid = opt.get('bid') or 0
    ask = opt.get('ask') or 0
    if bid > 0 and ask > 0:
        return (bid + ask) / 2, False
    return opt.get('lastPrice') or 0, True


def quote_warning(opt, today):
    """Flag quotes that look stale or unreliable (off-hours, thin expirations)."""
    reasons = []
    bid = opt.get('bid') or 0
    ask = opt.get('ask') or 0
    if bid <= 0 or ask <= 0:
        reasons.append("missing bid/ask, used lastPrice")
    elif (ask - bid) / ((ask + bid) / 2) > 0.10:
        reasons.append(f"wide spread {(ask - bid) / ((ask + bid) / 2) * 100:.0f}%")
    ltd = opt.get('lastTradeDate')
    if ltd:
        days = (today - exp_date(ltd)).days
        if days > 2:
            reasons.append(f"last traded {days} days ago")
    return "; ".join(reasons)


def main():
    a = parse_args()
    today = dt.datetime.now(UTC).date()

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

    if len(exp_dates) > 0:
        print(f"Found {len(exp_dates)} expiration dates.\n")
    else:
        print("Option chain not on Yahoo.\n")
        return 0

    # LEAP: an expiration inside the target month (handles December -> January rollover)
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

    calls = ((leap.get('options') or [{}])[0]).get('calls') or []
    if not calls:
        print(f"ERROR: no calls listed for the {leap_dt} expiration.", file=sys.stderr)
        return 1
    itm = [c for c in calls if c.get('inTheMoney')]
    leap_call = min(itm, key=lambda c: abs(c['strike'] - spot * a.itmleap)) if itm else \
        min(calls, key=lambda c: abs(c['strike'] - spot * a.itmleap))
    leap_mid, _ = mid_price(leap_call)

    cost = leap_mid * 100 * a.contracts

    print(f"Calculate for {a.contracts} contracts.")
    print(f"LEAP selected: {leap_dt} ${leap_call['strike']} call")
    print(f"  Bid/Ask: ${leap_call.get('bid') or 0:.2f}/${leap_call.get('ask') or 0:.2f} → Mid ${leap_mid:.2f}")
    w = quote_warning(leap_call, today)
    if w:
        print(f"  Warning: {w}")
    print(f"  Total cost: ${cost:,.0f}\n")

    # Next 5 expirations on or after today (compare calendar dates in UTC, not raw timestamps)
    upcoming = [u for u in exp_dates if exp_date(u) >= today][:5]

    total_income = 0
    print(f"Fetching weekly short legs ({a.weeklyotm} OTM calls):")
    for i, u in enumerate(upcoming, 1):
        print(f"  Fetching chain for expiration {exp_date(u).strftime('%b %d, %Y')}...")
        try:
            chain = fetch_chain(s, a.ticker, crumb, u)
        except YahooError as e:
            print(f"    Skipped: {e}")
            continue
        exp_dt = exp_date(u).strftime('%b %d, %Y')
        thu_dt = (exp_date(u) - dt.timedelta(days=1)).strftime('%b %d, %Y')

        calls = ((chain.get('options') or [{}])[0]).get('calls') or []
        if not calls:
            print(f"  Week {i}: {exp_dt} no calls listed, skipped")
            continue
        otm = [c for c in calls if not c.get('inTheMoney')]
        short_call = min(otm or calls, key=lambda c: abs(c['strike'] - spot * a.weeklyotm))
        mid, _ = mid_price(short_call)
        credit = mid * 100 * a.contracts
        total_income += credit

        print(f"  Week {i}: {exp_dt} ${short_call['strike']} call @ ${mid:.2f} (credit ${credit:,.0f})")
        w = quote_warning(short_call, today)
        if w:
            print(f"    Warning: {w}")
        print(f"    Sell on: {thu_dt}")

    print(f"\nTotal estimated income: ${total_income:,.0f}")
    if cost > 0:
        print(f"Estimated return on LEAP cost: {total_income / cost * 100:.1f}% (if all expire worthless)")
    else:
        print("Estimated return on LEAP cost: n/a (LEAP cost is $0)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
