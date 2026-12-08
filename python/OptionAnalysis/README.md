# OptionAnalysis

Python option analysis for a LEAP diagonal (poor-man's covered call): buy a long ITM LEAP call,
then estimate the income from selling the next 5 short-dated OTM calls against it.
Data comes from Yahoo Finance's option-chain endpoint.

Part of [LocalAICodingTests](https://github.com/razrman/LocalAICodingTests), a set of projects for testing local AI coding models.

## Files

| File | Purpose |
| --- | --- |
| `option_analysis.py` | Fixed, hardened version |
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
2. **Stale quotes on thin expirations.** Some extra expirations (e.g. Wed Dec 16, 2026) have very little trading. The $380 call there showed bid 33.50 / ask 37.60, last trade Dec 2, and OI 2, a mid of $35.55 against about $4 to $7 on the neighboring expirations. The fixed version prints a `Warning:` line when the spread is wider than 10%, the last trade is more than 2 days old, or bid/ask is missing. It does not change which strike is picked.
3. **`leapmonth = 12` crashed** (`datetime(year, 13, 1)`). The month window now rolls over to January of the next year.
4. **Division by zero** in the return percentage when the LEAP cost is 0. It now prints `n/a`.
5. **Missing `bid`/`ask` keys** raised `KeyError`. The code now uses `.get()` and falls back to `lastPrice`.
6. **Empty `calls` list** or a failed HTTP/JSON response produced a traceback. The code now reports the HTTP status and Yahoo's error body and exits cleanly, or skips that week.
7. The LEAP month match and the "upcoming expirations" filter compare UTC calendar dates.
8. Added `argparse` overrides (`--ticker`, `--itmleap`, `--weeklyotm`, `--leapyear`, `--leapmonth`, `--contracts`) with the same defaults.
