# OptionAnalysis

Python option analysis for a LEAP diagonal (poor-man's covered call): buy a long ITM LEAP call,
then estimate the income from selling the next 5 short-dated OTM calls against it.
Data comes from Yahoo Finance's option-chain endpoint.

Part of [LocalAICodingTests](https://github.com/razrman/LocalAICodingTests), a set of projects for testing local AI coding models.

## Files

| File | Purpose |
| --- | --- |
| `option_analysis.py` | Fixed version, with quote-quality checks when picking strikes |
| `option_analysis_original.py` | John's original script, unchanged |
| `requirements.txt` | `requests` |

## Setup (macOS)

```zsh
cd ~/Projects/OptionAnalysis
python3.12 -m venv .venv        # Homebrew Python 3.12 (OpenSSL 3); the system python3 3.9 triggers a urllib3 LibreSSL warning
source .venv/bin/activate
pip install -r requirements.txt
python option_analysis.py
```

Parameters are at the top of the script and can also be overridden on the command line:

```zsh
python option_analysis.py --ticker AAPL --itmleap 0.8 --weeklyotm 1.04 --leapyear 2028 --leapmonth 12 --contracts 5
python option_analysis.py --max-spread 0.20 --max-trade-age 3 --min-open-interest 0 --strike-window 0.05 --term-ratio 1.5
```

## Does Yahoo still work?

Yes. Checked on Dec 8, 2026 from the Mac mini M5 Pro. The original script ran end to end (exit 0):

- `https://fc.yahoo.com` answers HTTP 404 but still sets the `A3` cookie the crumb endpoint needs.
- `https://query2.finance.yahoo.com/v1/test/getcrumb` (and `query1`) return HTTP 200 with a crumb when that cookie is present. Without the cookie it returns HTTP 401 `Invalid Cookie`.
- `https://query2.finance.yahoo.com/v7/finance/options/TSLA?crumb=...` (and `query1`) return **HTTP 200** with the full chain.
- Without a crumb, or with a bad one, v7 returns **HTTP 401** `{"finance":{"result":null,"error":{"code":"Unauthorized","description":"Invalid Crumb"}}}`.

So Yahoo has not changed the URL format. The fixed version keeps the direct `requests` cookie + crumb approach and tries `query2` first, then `query1`.

## What was actually wrong, and what changed

1. **Expiration dates were shown one day early.** Yahoo's expiration timestamps are midnight **UTC** on the expiration day. In Pacific time, `datetime.fromtimestamp()` shows 4 PM the day before. For example, the contract `TSLA261209C...` expires Dec 9, 2026, but the original printed `Dec-08-2026`. The fixed version formats every expiration with UTC.
2. **Stale quotes on thin expirations.** Some extra expirations (e.g. Wed Dec 16, 2026) have very little trading. The $380 call there showed bid 33.50 / ask 37.60, last trade Dec 2, and OI 2, a mid of $35.55 against about $4 to $7 on the neighboring expirations. That one leg added about $17,800 to the income total. `option_analysis.py` now checks quote quality and skips or excludes such contracts (see "Contract selection rules" below).
3. **`leapmonth = 12` crashed** (`datetime(year, 13, 1)`). The month window now rolls over to January of the next year.
4. **Division by zero** in the return percentage when the LEAP cost is 0. It now prints `n/a`.
5. **Missing `bid`/`ask` keys** raised `KeyError`. The code now uses `.get()`. A contract with no bid or no ask is treated as untrustworthy and skipped (it no longer falls back to `lastPrice`).
6. **Empty `calls` list** or a failed HTTP/JSON response produced a traceback. The code now reports the HTTP status and Yahoo's error body and exits cleanly, or skips that week.
7. The LEAP month match and the "upcoming expirations" filter compare UTC calendar dates.
8. Added `argparse` overrides (`--ticker`, `--itmleap`, `--weeklyotm`, `--leapyear`, `--leapmonth`, `--contracts`) with the same defaults.

## Contract selection rules

For each short leg (and for the LEAP), the candidate strikes are ranked by distance from the target strike: `spot * weeklyotm` for the OTM short calls, `spot * itmleap` for the ITM LEAP calls. Short-leg candidates must be OTM (strike above spot); LEAP candidates must be ITM (strike below spot). Candidates must also be within `--strike-window` of the target (default ±5% of spot). The first candidate that passes every check below is selected.

A contract's quote is trustworthy when all of these hold:

| Check | Default | Flag |
| --- | --- | --- |
| Bid and ask are both above 0 | required | none |
| Spread `(ask - bid) / mid` is at most the limit, **or** the dollar spread is at most `--max-abs-spread` (so cheap OTM calls a few cents wide still pass) | 15% or $0.10 | `--max-spread`, `--max-abs-spread` |
| Last trade is within N trading days (weekdays; weekends don't count, market holidays are not excluded) | 2 | `--max-trade-age` |
| Open interest + today's volume is at least the minimum | 10 | `--min-open-interest` (0 turns it off) |
| **Short legs only, term-structure check:** the mid is at most `--term-ratio` times the lowest mid at the same strike among the later expirations (up to 2 ahead). Call prices should not drop as expiration moves out, so an earlier expiration priced far above a later one is a stale quote. Later quotes that fail their own checks are ignored. If a later expiration doesn't list the strike, its nearest listed strike (within 1%) is used. | 1.5x | `--term-ratio` |

The script prints every skipped strike with the reasons it failed, and the replacement strike if a different one was used. If no candidate in the window passes, that week is **excluded from the totals**, and the output says so. If no LEAP candidate passes, the script stops with an error.

**Pricing:** each leg shows both the mid and the bid. The totals are:
- **mid:** short-leg income at mid, LEAP cost at mid.
- **conservative:** short-leg income at the bid (what you'd receive selling), LEAP cost at the ask (what you'd pay buying).

### Result on Dec 8, 2026 (TSLA, after the close)

Before these rules, the 5 weekly legs totaled **$25,335** mid, a **41.3%** return on the LEAP. About $17,775 of that came from the stale Dec 16 $380 call.

With these rules, the Dec 16 expiration was excluded because every strike near the $379 target failed one or more checks: last trade 3–4 trading days ago, open interest + volume under 10, or a mid 4–7x the Dec 18 mid at the same strike. The other 4 weeks used the $380 call. Totals: **$7,125** mid (11.6%), and **$7,045** conservative (11.2%, bid income against the LEAP ask).
