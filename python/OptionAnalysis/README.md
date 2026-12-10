# OptionAnalysis

Python option analysis for covered calls, with an optional LEAP diagonal (poor-man's covered call) mode.

- **Default: covered call.** You own 100 shares per contract and sell short-dated OTM calls against them.
- **`--leap`: LEAP diagonal.** The long side is an ITM LEAP call instead of shares. The LEAP chain is only fetched in this mode. (John's retirement account doesn't allow LEAPs to back covered calls, so this mode is off by default.)

The script analyzes **one** short call: the following week's Friday expiration, sold on the Wednesday or Thursday of the prior week. It shows the three possible outcomes at expiration with model probabilities, a scenario table, and a payoff chart.
Data comes from Yahoo Finance's option-chain endpoint.

Part of [LocalAICodingTests](https://github.com/razrman/LocalAICodingTests), a set of projects for testing local AI coding models.

## Files

| File | Purpose |
| --- | --- |
| `option_analysis.py` | Main script: quote-quality strike selection, Friday schedule, outcome zones, scenarios, charts |
| `docs/` | Example payoff chart PNGs (covered call and LEAP mode) |
| `output/` | Chart PNGs from the latest run (git-ignored) |
| `option_analysis_original.py` | John's original script, unchanged |
| `requirements.txt` | `requests`, `matplotlib` |
| `positions.example.json` | Example positions file for the roll / stop-loss section (copy to `positions.json`, git-ignored) |

## Setup (macOS)

```zsh
cd ~/Projects/OptionAnalysis
python3.12 -m venv .venv        # Homebrew Python 3.12 (OpenSSL 3); the system python3 3.9 triggers a urllib3 LibreSSL warning
source .venv/bin/activate
pip install -r requirements.txt
python option_analysis.py
```

**Python version:** the script runs on Python 3.9 through 3.12 and is executable (`./option_analysis.py`). It had a nested-same-quote f-string, which only Python 3.12+ accepts, so `python3 option_analysis.py` with the system Python 3.9 failed with `SyntaxError: f-string: expecting '}'`. That is fixed. To run with the system Python, install the dependencies for it once:

```zsh
/usr/bin/python3 -m pip install --user -r requirements.txt
python3 option_analysis.py
```

The system Python 3.9 prints a harmless `NotOpenSSLWarning` from urllib3 (it is built against LibreSSL). It does not appear with `--help`, because `requests` is only imported once data is fetched.

`python3 option_analysis.py --help` lists every option with its default, grouped (core / covered call vs `--leap` / quote quality / roll & positions / stop-loss / momentum / output-charts), plus example commands. `--help` exits before any network call.

Parameters are at the top of the script and can also be overridden on the command line:

```zsh
python option_analysis.py --ticker AAPL --itmleap 0.8 --weeklyotm 1.05 --leapyear 2028 --leapmonth 12 --contracts 5
python option_analysis.py --max-spread 0.20 --max-trade-age 3 --min-open-interest 0 --strike-window 0.05 --term-ratio 1.5
python option_analysis.py --sell-day thu          # sell on the prior week's Thursday instead of Wednesday
python option_analysis.py --leap                  # LEAP diagonal instead of covered call
python option_analysis.py --no-chart              # skip the PNG charts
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
- **mid:** short-leg income at mid; cost basis at mid (LEAP) or spot (shares).
- **conservative:** short-leg income at the bid (what you'd receive selling); LEAP cost at the ask (what you'd pay buying). Shares are valued at spot.

### Earlier result on Dec 8, 2026 (TSLA, after the close, next 5 expirations incl. Mon/Wed)

Before these rules, the 5 weekly legs totaled **$25,335** mid, a **41.3%** return on the LEAP. About $17,775 of that came from the stale Dec 16 $380 call.

With these rules, the Dec 16 expiration was excluded because every strike near the $379 target failed one or more checks: last trade 3–4 trading days ago, open interest + volume under 10, or a mid 4–7x the Dec 18 mid at the same strike. The other 4 weeks used the $380 call. Totals: **$7,125** mid (11.6%), and **$7,045** conservative (11.2%, bid income against the LEAP ask).

## Position mode

| Mode | Flag | Long side | Cost basis | Scenario columns |
| --- | --- | --- | --- | --- |
| Covered call (default) | none | 100 owned shares per contract | `contracts * 100 * spot` | short-call P/L, share P/L `(S_exp - spot) * 100 * C`, combined, vs just holding the shares |
| LEAP diagonal | `--leap` | ITM LEAP call in `--leapyear`/`--leapmonth` | LEAP mid (and ask) `* 100 * C` | short-call P/L, LEAP value change, combined |

Returns are income divided by that cost basis.

## Target: the following week's Friday expiration

John (Dec 8, 2026): "Only do the analysis for the following week's Friday option. The multi week was from faulty premise in my original program." Earlier versions planned 5 weekly legs. Legs 2–5 were priced with today's quotes for expirations 2–6 weeks out, which overstated the premium you'd get when selling them about 9 days before expiry. The multi-week schedule, the Black-Scholes estimates for future legs, the weekly income table, the multi-week totals and the all-legs chart are removed.

The script now analyzes exactly **one** short call, priced with its **live quote** (the quote-quality checks and replacement-strike logic still apply):

- Only **Friday** expirations are used. If Yahoo lists no Friday in a week but lists a **Thursday**, that Thursday is used and marked "holiday-shortened week" (on TSLA: Dec 24 and Dec 31, 2026).
- The short call is sold on the **Wednesday** (`--sell-day wed`, default) or **Thursday** (`--sell-day thu`) of the week before the expiration week: 9 or 8 days before a Friday expiration.
- **Run Monday–Thursday of week W:** target = the Friday of week W+1 (the following week).
- **Run Friday–Sunday of week W:** the upcoming sell day is in week W+1, so target = the Friday of week W+2 (the next week after the upcoming sell day).
- The output prints the rule used, the sell day and the target expiration. If the planned sell day has already passed (for example, run on Thursday with `--sell-day wed`), it says so; the premium is still today's live quote.

| Run on | Target expiration (sell Wed) | Sell day |
| --- | --- | --- |
| Mon Dec 7 – Thu Dec 10, 2026 | Fri Dec 18, 2026 | Wed Dec 9 |
| Fri Dec 11 – Sun Dec 13, 2026 | Thu Dec 24, 2026 (holiday-shortened week) | Wed Dec 16 |
| Mon Dec 14 – Thu Dec 17, 2026 | Thu Dec 24, 2026 (holiday-shortened week) | Wed Dec 16 |

## Multi-ticker scan (`--scan`)

`python3 option_analysis.py --scan` compares covered-call weekly income across several tickers at the **same target expiration** as the normal mode (the following week's Friday, or the Thursday of a holiday-shortened week). `--scan NVDA AMD AVGO` scans only the tickers you list. With no tickers, the default list is:

`TSLA PLTR COIN MSTR HOOD NVDA AMD AVGO META AMZN GOOGL SPCX`

Scan mode uses the same Yahoo cookie/crumb/v7 access and the same quote-quality checks as the normal mode. It skips momentum and charts and does not read or write `positions.json`. A ticker that fails (unknown symbol, no option data, no weekly expiration in the target week) is listed at the bottom of the table with a note; the other tickers still run.

For each ticker the table shows:

- **Spot**, and **Wkly**: `yes` if Yahoo lists at least 2 upcoming Friday/Thursday weekly expirations.
- **ATM IV** (average of the ATM call and put IV on the target expiration) and **RV20** (20-day realized volatility from daily closes).
- The **call nearest spot × `--weeklyotm`** (default **1.05**, 5% OTM): strike, bid, mid, **Spr%** = (ask − bid) / mid, open interest, volume, and **QQ** pass/fail for the quote-quality checks.
- **Prem/ct** at mid and at bid (per contract, ×100).
- **Wk yld** = mid / spot, and **Ann×52** = Wk yld × 52 (simple, not compounded).
- **100 sh cost**, and **Afford**: how many contracts (100 shares each) the capital covers. `--capital DOLLARS` sets it; the default is the cost of 500 TSLA shares at the live TSLA spot.
- **P(worthl)**: risk-neutral lognormal probability that the stock is at or below the strike at expiration, over the sell→expiry horizon, using the IV implied by the call's mid.
- **Earnings**: next earnings date (`*` = estimated). `!` marks **EARNINGS BEFORE EXPIRY** (earnings on or before the expiration), repeated in the notes.
- **Liq**: which check failed (`spread`, `OI`, `stale`, `term`), or `ok`.

Rows are sorted by weekly yield (mid), highest first. If the nearest strike fails the quote checks and the normal mode would choose a different strike, a note shows that replacement strike.

```zsh
python3 option_analysis.py --scan
python3 option_analysis.py --scan NVDA AMD AVGO --capital 100000
```

### Scan on Wed Dec 9, 2026 (default list, `--weeklyotm 1.05`)

Target expiration Fri Dec 18, 2026, sold Wed Dec 9. Capital: $177,930 (cost of 500 TSLA shares at $355.86).

```text
Ticker             Spot  Wkly   ATM IV     RV20   Strike      Bid      Mid   Spr%      OI     Vol    QQ  Prem/ct mid  Prem/ct bid   Wk yld   Ann×52  100 sh cost  Afford  P(worthl)      Earnings  Liq
---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
MSTR              70.16   yes   110.1%   105.8%       74     3.10     3.15    3.2    1053     675  pass          315          310    4.49%     233%        7,016      25      65.5%       Feb 04*  ok
AMD              434.43   yes    87.7%   106.8%      455    15.15    15.38    2.9     427     239  pass        1,538        1,515    3.54%     184%       43,442       4      65.6%       Feb 02*  ok
AVGO             313.83   yes    86.3%    75.4%      330    10.00    10.07    1.5    7833    2594  pass        1,007        1,000    3.21%     167%       31,383       5      67.1%      Dec 09 !  ok
NVDA             132.24   yes    84.5%   125.8%      139     4.20     4.22    1.2    2299     358  pass          422          420    3.19%     166%       13,224      13      67.1%       Feb 24*  ok
COIN             108.00   yes    85.7%    85.4%      113     3.20     3.42   13.1     803     301  pass          342          320    3.17%     165%       10,800      16      66.2%       Feb 11*  ok
HOOD              71.98   yes    78.7%    73.2%       76     1.77     1.84    8.1    3657     667  pass          184          177    2.56%     133%        7,198      24      69.7%       Feb 10*  ok
SPCX             137.64   yes    64.6%    57.5%      145     2.71     2.75    2.9   27089    6806  pass          275          271    2.00%     104%       13,764      12      71.3%       Feb 09*  ok
TSLA             355.86   yes    55.3%    72.0%    372.5     5.40     5.60    7.1     350     346  pass          560          540    1.57%      82%       35,586       5      72.0%       Jan 27*  ok
PLTR             187.58   yes    56.9%    63.2%    197.5     2.50     2.59    6.9     294     140  pass          259          250    1.38%      72%       18,758       9      74.6%       Feb 01*  ok
META             649.43   yes    47.3%    47.0%      680     7.25     7.30    1.4   11759     308  pass          730          725    1.12%      58%       64,943       2      75.2%       Jan 27*  ok
GOOGL            282.62   yes    43.4%    46.1%    297.5     2.16     2.25    8.0     866     103  pass          225          216    0.80%      41%       28,262       6      79.6%       Feb 03*  ok
AMZN             258.52   yes    41.2%    38.6%    272.5     1.64     1.73   11.0    2122     177  pass          174          164    0.67%      35%       25,852       6      81.4%       Feb 04*  ok

Columns: Wkly = at least 2 upcoming Friday/Thursday expirations listed; ATM IV = target-expiration ATM call/put; RV20 = 20-day realized vol;
  Spr% = (ask − bid) / mid; QQ = quote-quality checks for the nearest call; Prem/ct = premium per contract (×100); Wk yld = mid / spot;
  Ann×52 = Wk yld × 52 (simple, not compounded); Afford = contracts coverable with the capital (100 shares each);
  P(worthl) = risk-neutral probability S ≤ strike at expiry over the sell→expiry horizon, IV from the call's mid;
  Earnings: * = estimated date, ! = EARNINGS BEFORE EXPIRY; Liq: spread / OI / stale / term = failed check, ok = passes.
Sorted by weekly yield (mid), highest first; tickers without data are listed last.

Notes:
  - AVGO: EARNINGS BEFORE EXPIRY — earnings Wed Dec 09, 2026, expiration Fri Dec 18
```

### Sizing & consensus table (second table in scan mode)

Scan mode prints a second table, **Sizing & consensus**, after the scan table. It is sorted by capital needed, lowest first; tickers without a contract count are listed last.

**Target-income contract count** (`--target-income LOW HIGH`, default `2100 2350`):

- **Contracts**: the smallest number of contracts whose premium **at bid** reaches LOW.
- **Prem@bid** / **Prem@mid**: that count × the premium per contract, at bid and at mid.
- **Fits**: `yes` if Prem@bid ≤ HIGH; `OVER` if it exceeds HIGH. OVER means no whole number of contracts lands inside the range (for example AMD at about $1,460 per contract: 1 = $1,460, 2 = $2,920). The notes list the nearest counts.
- **Capital**: Contracts × 100 × spot. **Spot** is repeated in this table so it sits next to the sizing.

**Analyst consensus** from Yahoo `quoteSummary` (`financialData`; forward P/E from `defaultKeyStatistics`, falling back to `summaryDetail`), using the same cookie and crumb:

- **Rating** (`recommendationKey`: strong_buy / buy / hold / sell…), **Mean(1-5)** (`recommendationMean`, 1 = strong buy, 5 = sell), **#Analysts**.
- **Target mean** and **Low-High** analyst price targets.
- **Analyst target\***: the % difference between the mean target and spot, with **(below target)** when the mean target is ≥ 10% above spot, **(above target)** when it is below spot, and **(near target)** otherwise.
- **Fwd P/E**.

\* Analyst target = mean of Yahoo's analyst 12-month price targets (#Analysts analysts); a consensus opinion, not a valuation or forecast.

If Yahoo has no consensus for a ticker, those cells show `-` and a note says why; the rest of the scan still runs.

### Scan on Wed Dec 9, 2026, later run (default list, `--weeklyotm 1.05`, `--target-income 2100 2350`)

```text
=== Multi-ticker covered-call scan (12 tickers) ===
Target expiration: Fri Dec 18, 2026; sell day Wed Dec 09, 2026; 9 days sell→expiry (run on Wednesday (Mon-Thu): target = Friday of the following week).
Short-call strike target: spot × 1.05. Capital: $177,474 (cost of 500 TSLA shares at $354.95).
Quote checks: bid & ask > 0; spread/mid <= 15% (or spread <= $0.10); last trade within 2 trading days; OI + volume >= 10; mid <= 1.5x lowest later-expiration mid at the same strike.

Ticker             Spot  Wkly   ATM IV     RV20   Strike      Bid      Mid   Spr%      OI     Vol    QQ  Prem/ct mid  Prem/ct bid   Wk yld   Ann×52  100 sh cost  Afford  P(worthl)      Earnings  Liq
---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
MSTR              70.44   yes   111.8%   106.4%       74     3.30     3.35    3.0    1053     686  pass          335          330    4.76%     247%        7,044      25      64.4%       Feb 04*  ok
AMD              434.14   yes    88.5%   106.7%      455    14.60    14.88    3.7     427     240  pass        1,488        1,460    3.43%     178%       43,414       4      66.0%       Feb 02*  ok
AVGO             313.15   yes    88.1%    75.4%      330    10.35    10.35    0.0    7833    3005  pass        1,035        1,035    3.31%     172%       31,315       5      67.3%      Dec 09 !  ok
NVDA             132.14   yes    85.4%   125.8%      139     4.25     4.28    1.2    2299     358  pass          428          425    3.24%     168%       13,214      13      67.1%       Feb 24*  ok
COIN             108.15   yes    85.0%    85.6%      114     3.25     3.40    8.8     213     638  pass          340          325    3.14%     163%       10,815      16      67.7%       Feb 11*  ok
SPCX             136.88   yes    64.6%    57.3%      143     3.15     3.25    6.2    2174     302  pass          325          315    2.37%     123%       13,688      12      68.0%       Feb 09*  ok
HOOD              72.89   yes    77.4%    74.3%       77     1.50     1.66   18.7    1007     179  FAIL          166          150    2.27%     118%        7,289      24      70.8%       Feb 10*  spread
TSLA             354.95   yes    55.3%    72.1%    372.5     5.50     5.65    5.3     350     348  pass          565          550    1.59%      83%       35,495       5      72.5%       Jan 27*  ok
PLTR             188.51   yes    56.5%    63.4%    197.5     2.86     2.91    3.1     294     145  pass          290          286    1.54%      80%       18,851       9      72.4%       Feb 01*  ok
META             648.48   yes    47.5%    47.0%      680     7.60     7.67    2.0   11759     360  pass          768          760    1.18%      62%       64,848       2      75.1%       Jan 27*  ok
GOOGL            281.59   yes    43.9%    46.1%      295     3.00     3.05    3.3    4465    3666  pass          305          300    1.08%      56%       28,159       6      75.7%       Feb 03*  ok
AMZN             256.98   yes    41.0%    38.7%      270     2.08     2.17    7.9   22816     676  pass          216          208    0.84%      44%       25,698       6      78.7%       Feb 04*  ok

Columns: Wkly = at least 2 upcoming Friday/Thursday expirations listed; ATM IV = target-expiration ATM call/put; RV20 = 20-day realized vol;
  Spr% = (ask − bid) / mid; QQ = quote-quality checks for the nearest call; Prem/ct = premium per contract (×100); Wk yld = mid / spot;
  Ann×52 = Wk yld × 52 (simple, not compounded); Afford = contracts coverable with the capital (100 shares each);
  P(worthl) = risk-neutral probability S ≤ strike at expiry over the sell→expiry horizon, IV from the call's mid;
  Earnings: * = estimated date, ! = EARNINGS BEFORE EXPIRY; Liq: spread / OI / stale / term = failed check, ok = passes.
Sorted by weekly yield (mid), highest first; tickers without data are listed last.

=== Sizing & consensus (target income $2,100-$2,350 per week at bid) ===
Ticker             Spot  Contracts   Prem@bid   Prem@mid   Fits      Capital  Rating      Mean(1-5)  #Analysts  Target mean           Low-High  Analyst target*           Fwd P/E
---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
MSTR              70.44          7      2,310      2,345    yes       49,308  strong_buy       1.25         15       233.27            165-435  +231.2% (below target)        4.1
NVDA             132.14          5      2,125      2,138    yes       66,070  buy              1.67         58       236.59            130-369  +79.0% (below target)         8.0
COIN             108.15          7      2,275      2,380    yes       75,705  buy              1.82         35       179.25             85-280  +65.7% (below target)        43.4
AMD              434.14          2      2,920      2,975   OVER       86,827  strong_buy       1.35         49       646.82          500-1,250  +49.0% (below target)        24.7
AVGO             313.15          3      3,105      3,105   OVER       93,945  strong_buy       1.28         47       516.62            398-660  +65.0% (below target)        16.2
SPCX             136.88          7      2,205      2,275    yes       95,816  buy              1.68         39       253.03             70-800  +84.9% (below target)        41.1
HOOD              72.89         14      2,100      2,317    yes      102,039  buy              1.61         31       121.00             59-170  +66.0% (below target)        21.3
TSLA             354.95          4      2,200      2,260    yes      141,979  buy              2.31         42       409.74            128-600  +15.4% (below target)       163.9
PLTR             188.51          8      2,288      2,324    yes      150,808  buy              1.72         31       223.06             80-274  +18.3% (below target)        73.5
META             648.48          3      2,280      2,302    yes      194,544  strong_buy       1.40         59       842.92          685-1,050  +30.0% (below target)        18.2
GOOGL            281.59          7      2,100      2,135    yes      197,115  strong_buy       1.42         55       392.67            300-500  +39.4% (below target)        18.3
AMZN             256.98         11      2,288      2,382    yes      282,672  strong_buy       1.32         61       326.65            230-405  +27.1% (below target)        23.5

Columns: Contracts = smallest number of contracts whose premium at bid reaches $2,100; Prem@bid / Prem@mid = that count x premium per contract;
  Fits = yes if Prem@bid <= $2,350, OVER if not (then no count fits the range; see notes); Capital = Contracts x 100 x spot;
  Rating / Mean(1-5) / #Analysts / Target mean / Low-High = Yahoo analyst consensus (financialData; 1 = strong buy, 5 = sell);
  Fwd P/E = Yahoo forward P/E.
  * Analyst target = mean of Yahoo's analyst 12-month price targets (#Analysts analysts); a consensus opinion, not a valuation or forecast.
    Shown as the % difference from spot, with: (below target) = mean target >= 10% above spot, (above target) = mean target below spot, (near target) = otherwise.
Sorted by capital needed, lowest first; tickers without a contract count are listed last.

Notes:
  - AVGO: EARNINGS BEFORE EXPIRY — earnings Wed Dec 09, 2026, expiration Fri Dec 18
  - HOOD: nearest call $77 fails quote checks: wide spread 18.7%
  - HOOD: main-mode replacement would be the $76 call (mid $1.98, weekly yield 2.72%)
  - AMD: no contract count lands in $2,100-$2,350 at bid ($1,460/contract); nearest: 1 contract = $1,460 at bid (below $2,100), 2 contracts = $2,920 at bid (above $2,350)
  - AVGO: no contract count lands in $2,100-$2,350 at bid ($1,035/contract); nearest: 2 contracts = $2,070 at bid (below $2,100), 3 contracts = $3,105 at bid (above $2,350)
```

## Income this week

The **Income this week** block shows the premium for the position at mid and at bid, and the return on the cost basis (share cost, or LEAP cost in `--leap` mode) **for the week**. A secondary line gives a simple annualized figure (×52, assuming the same premium every week, not compounded). The contracts count is printed in the header (default **5 contracts = 500 shares**).

## Outcome zones at expiration

For a short call with strike K and premium P per share (mid), for C contracts:

| Zone | Underlying at expiration | Short-leg result | Covered-call mode |
| --- | --- | --- | --- |
| 1. Expires worthless | `S <= K` | keep the full credit `P * 100 * C` | same |
| 2. Partial gain | `K < S < K + P` | `P - (S - K)` per share, still positive | shares are called at K; combined result still positive |
| 3. Above breakeven | `S >= K + P` (breakeven `K + P`) | the short leg loses $1 per $1 above breakeven | labeled **"Called away / opportunity cost"**: the shares are called at K, so the position keeps the premium plus the gain up to K, but gives up any rise above K. The opportunity cost vs just holding the shares equals the short-leg P/L. |

In `--leap` mode, zone 3 keeps the "Loss (short leg)" wording.

**Probabilities.** These use a risk-neutral lognormal model:
- `P(S_T <= X) = N( (ln(X/S) - (r - σ²/2) T) / (σ √T) )`.
- σ is the implied volatility solved with Black-Scholes from the selected contract's **mid** quote. If that fails, Yahoo's `impliedVolatility` is used.
- r is `--rate` (default 4%). Dividends are ignored.
- T is the holding period: from 4:00 PM ET on the **sell day** to 4:00 PM ET on the expiration (~8–9 days). The premium is the live quote, which is priced over now→expiry; if the sell day is tomorrow, that's one day longer, so the risk-neutral EV can be slightly positive.
- The **1-sigma expected move** is `spot * σ * √T`, and the lognormal ±1σ range `spot * exp(±σ√T)` is also shown.
- The **risk-neutral expected short-leg P/L** is `P - e^{rT} * BS_call`. It's about $0 by construction, because the premium is roughly the risk-neutral value of the expected payoff. Treat it as a pricing check, not a forecast.

**Scenario table** at spot −5%, K, K + P/2, K + P, spot +5%, +10%, +15% (prices within 0.5% of spot are merged into one row):
- Short-leg P/L: `(P - max(S - K, 0)) * 100 * C`.
- Covered call: share P/L `(S - spot) * 100 * C`, combined = short + shares. Above K the combined result is flat at `(K - spot + P) * 100 * C`, the capped maximum.
- LEAP mode: LEAP value change = Black-Scholes value of the LEAP at the scenario price, with its time to expiration reduced by the time from now to the short expiration, minus the LEAP's Black-Scholes value now. Both use the IV solved from the LEAP's mid. Because the LEAP's delta is below 1, the combined result can drift down as the stock rises far above K.

**Chart** (`--chart`, default on; `--no-chart` disables): one payoff chart is saved to `output/` next to the script, `payoff_covered_call.png` or `payoff_leap.png`. It plots the short-call P/L and the combined P/L against the underlying at expiration. The zones are shaded green, yellow and red and labeled with their probabilities. Dotted vertical lines mark spot, K and K+P.

![Covered call payoff](docs/payoff_covered_call.png)

### Result on Tue Dec 8, 2026 (TSLA, covered-call mode, 5 contracts)

Spot $364.70. Run on Tuesday (Mon–Thu), so the target is the following week's Friday, **Fri Dec 18, 2026**, sold **Wed Dec 9**. Selected $380 call (1.04 × spot = $379.29; that run's `--weeklyotm` default was 1.04, now 1.05): mid $7.03, bid $7.00.

- Income this week if the call expires worthless: **$3,512** mid, **$3,500** bid.
- Return on the $182,350 share cost for the week: **1.93%** mid, 1.92% bid. Simple annualized (×52): 100.2% mid.
- Zone probabilities: worthless 69.8%, partial 7.1%, called away / opportunity cost 23.1%.

## Momentum / fear-&-greed heuristic

Shown near the top of the output (`--no-momentum` turns it off). It's a **heuristic, not a forecast**. It scores the stock from 0 (extreme fear / bearish) to 100 (extreme greed / bullish), using about 1 year of daily closes from Yahoo's v8 chart endpoint (same cookie/crumb session) plus the option chain.

| Component | Raw value | Score 0 → 100 | Weight |
| --- | --- | --- | --- |
| RSI(14), Wilder | RSI | RSI itself (0–100) | 15% |
| Price vs 20-day SMA | % above/below | −6% → 0, +6% → 100 | 10% |
| Price vs 50-day SMA | % | −10% → 0, +10% → 100 | 10% |
| Price vs 200-day SMA | % | −20% → 0, +20% → 100 | 5% |
| 5-day return | % | −6% → 0, +6% → 100 | 10% |
| 20-day return | % | −12% → 0, +12% → 100 | 10% |
| MACD histogram (12/26/9) | sign and slope | positive 70 / negative 30, ±15 if rising/falling | 10% |
| Distance from 52-week high | % | −30% → 0, 0% → 100 | 10% |
| ATM IV vs 20-day realized vol | IV / RV − 1 | +60% → 0 (fear), −30% → 100 (complacent) | 10% |
| Put/call volume, next 2 weekly expirations | ratio | 1.3 → 0, 0.5 → 100 | 5% |
| Put/call open interest, next 2 weekly expirations | ratio | 1.5 → 0, 0.6 → 100 | 5% |

The weights are in `MOMENTUM_WEIGHTS` near the top of the momentum section of `option_analysis.py`. Components that can't be computed are dropped and the rest are re-weighted.

Labels: 0–20 Extreme Fear, 20–40 Fear, 40–60 Neutral, 60–80 Greed, 80–100 Extreme Greed.

**Covered-call read:**
- Fear or Neutral: favorable for selling covered calls. If the trend is still falling (MACD histogram falling or 5-day return below −1%), the read adds "watch the downside on the shares".
- Greed: somewhat higher called-away risk; consider a slightly farther OTM strike.
- Extreme Greed: suggest a farther OTM strike (+`--greed-otm-bump`, default 2% of spot) or skipping a week. `--momentum-adjust` applies that bump to the short-leg target strike; otherwise it's only a suggestion.

## Roll recommendation for an open short call

This section only appears when an open short call is given, either on the command line or in a positions file:

```zsh
python option_analysis.py --current-strike 380 --current-expiry 2026-12-11 \
    --sell-date 2026-12-02 --sell-spot 372.50 --sell-premium 6.80
python option_analysis.py --positions positions.json
```

**`positions.json`** (git-ignored; `positions.example.json` is committed) stores the values **at sell time**, so you don't retype them each week:

```json
{
  "positions": [
    {"ticker": "TSLA", "strike": 380, "expiry": "2026-12-11", "contracts": 5,
     "sell_date": "2026-12-02", "sell_spot": 372.50, "sell_premium": 6.80}
  ]
}
```

Command-line `--current-*` / `--sell-*` flags replace the file's entries for the same ticker. Spot and the open call's live bid/ask come from Yahoo at run time and are printed as inputs.

The section prints:
- Spot vs strike (OTM/ITM, % of strike) and the call's delta (Black-Scholes from the IV solved from the mid).
- Stock move since sale: sell_spot → current spot, %.
- Premium captured so far: sell_premium − current ask, in $ and % of the original premium. Also the residual (buyback ask) as % of the original premium.
- Decision day: `--as-of-day mon|tue|wed|thu|fri`, defaulting to today's weekday.

Rules, checked in this order:

| Case | Condition | Recommendation |
| --- | --- | --- |
| c | Call ITM (spot > strike) | ROLL UP-AND-OUT or LET SHARES BE CALLED AWAY. Shows next week's call at the same strike and at the target strike, with the net credit/debit of each, the assignment risk, and the called-away outcome. |
| a | Buyback ask ≤ `--roll-threshold` (default $0.50) **or** residual ≤ `--roll-pct` of the original premium (default 10%), and decision day Wednesday or earlier | ROLL NOW: buy back at ~ask, sell-to-open next Friday's target call at ~mid, with the net credit of the roll. |
| b | Still OTM, but spot within `--near-strike` of the strike (default 3%) or delta ≥ `--roll-delta` (default 0.30), Wednesday or earlier | WAIT until Thursday. Shows the estimated Thursday value (Black-Scholes, same spot and IV, one fewer day per day until Thursday). |
| b′ | Near the strike, Thursday or later | RE-EVALUATE TODAY: compares the buyback with next week's calls. |
| d | Far OTM but residual above the thresholds | COMPARE rolling now vs Thursday, with the estimated Thursday value and the net roll either way. |

The "next week" expiration is the next Friday (or holiday-Thursday) weekly expiration after the open call's expiry. After the recommendation, the script prints a ready-to-paste `positions.json` entry for the suggested next-week call, using today's spot and mid as `sell_spot` / `sell_premium`. It only writes to the file when `--record` is passed; `--record` appends the entry. The momentum score is added as context: greed reinforces rolling up-and-out when ITM, and fear lowers called-away risk.

## Stop-loss check on the open short call

Part of the roll section. `--stop-pct` defaults to 180 (0 turns it off). It compares the current buyback ask with the original premium. It is **not a naked trigger**:

| Status | Meaning |
| --- | --- |
| OK | Buyback ask < stop level |
| WATCH | Buyback ask ≥ stop level, but the confirmations aren't all met (or ≤ 2 days to expiry with spot below the strike, when the remaining time value usually decays) |
| STOP | Buyback ask ≥ stop level **and** both confirmations are met |

Confirmations:
- **A, price/delta:** the price is above breakeven (strike + original premium), or delta ≥ `--stop-delta` (default 0.60). The price is the last daily close from the chart history when available. Yahoo's `regularMarketPrice` can be intraday.
- **B, trend:** the momentum score is Greed or higher, or the price is above its 5-day SMA.

When the status is STOP or WATCH, the alternatives are shown side by side:
- (a) Buy back at the ask: the call P/L, the share gain since sale, and the combined P/L.
- (b) Roll up-and-out to next Friday at the lowest higher strike that gives a net credit (or the best net if none does).
- (c) Let the shares be called away: the combined P/L at the strike.

Because you own the shares, the combined position is still profitable while the call is ITM, up to the cap. The stop mainly protects against capped upside, not against a cash loss on the position.

With `--no-momentum`, confirmation B can't be evaluated (the 5-day SMA comes from the momentum history), so a stop level that is reached stays at WATCH. In `--leap` mode the alternatives are worded for the long LEAP instead of shares, and the long-leg change is approximate (intrinsic value only; the LEAP's time value isn't revalued).

### Example on Dec 8, 2026: hypothetical open short $360 call, Fri Dec 11 expiry, sold Dec 2 at $6.00 with the stock at $350

```zsh
python option_analysis.py --current-strike 360 --current-expiry 2026-12-11 \
    --sell-date 2026-12-02 --sell-spot 350 --sell-premium 6.00
```

```text
  Stop-loss check (stop level 180% of original premium):
    Buyback ask $11.20 = 187% of original premium $6.00 → at/above the stop level
    Confirmation A (price/delta): price $364.70 vs breakeven K+premium $366.00, delta 0.60 vs 0.60 → met
    Confirmation B (trend): momentum 32 (Fear), 5-day SMA $398.56 → not met
    STOP-LOSS STATUS: WATCH — stop level reached but confirmations are incomplete (or little time left); don't buy back on a spike alone
    Alternatives side by side:
      (a) Buy back at ask $11.20: call P/L $-2,600; shares P/L since sale $7,350; combined $4,750
      (b) Roll up-and-out: buy back $11.20, sell Fri Dec 18 $365 call at ~$13.43 → net credit $2.23/share ($1,113)
      (c) Let shares be called away at $360: share gain $360 − $350.00 plus premium $6.00 → combined $8,000
    Note: you own the shares, and at the cap the combined position is still up $8,000 vs the sell-time stock price ($350.00).
```

The buyback cost is 187% of the premium, above the 180% stop level, but the trend doesn't confirm it (momentum 32, Fear; price below the 5-day SMA), so the status is **WATCH**, not STOP. This is exactly the early-spike case: the level alone doesn't trigger a buyback. With the momentum score patched to 72 (Greed) in a test, the same position reports **STOP**. Even then, all three alternatives leave the combined position in profit: +$4,750 buying back, a +$2.23/share net credit rolling to the Dec 18 $365, and +$8,000 if the shares are called away.

## Hourly option-chain collector (`collector/chain_collector.py`)

Snapshots option chains during US regular hours so later analysis can use intraday history instead of only live quotes.

- **Tickers:** the scan default list, `TSLA PLTR COIN MSTR HOOD NVDA AMD AVGO META AMZN GOOGL SPCX`. Override with `--tickers NVDA AMD`.
- **Per run and ticker:** spot, the **next 2 weekly expirations** (Friday, or the actual expiry when Friday is a holiday, e.g. a Thursday), and **all calls and puts** with strikes within **±20% of spot** (`--window`).
- **Columns:** `snapshot_utc, snapshot_et, ticker, spot, expiry, right, strike, contract_symbol, bid, ask, mid, last, last_trade_utc, last_trade_et, volume, open_interest, iv`.
- **Storage:** appends to `data/chains/<YYYY-MM-DD>/<TICKER>.csv` (date = snapshot date in ET). Log: `data/chains/collector.log` (rotating, 2 MB × 3). `data/` is git-ignored.
- **Market calendar:** skips weekends and NYSE full-day holidays (list for 2026–2028 in the script). With `--scheduled` (used by launchd) it also skips outside 9:30–16:00 ET, or 9:30–13:00 ET on early-close days. `--force` collects anyway (tests).
- **Politeness:** 0.6–0.9 s delay between Yahoo requests (`--delay`); retries with exponential backoff on HTTP 429/5xx; refreshes the cookie/crumb on 401. A run over 12 tickers (36 requests) takes about 30 s.
- **Exit code:** 0 = ok or skipped, 1 = source unavailable, 2 = some tickers failed (others are still written).

```zsh
.venv/bin/python collector/chain_collector.py                 # one manual run, default tickers
.venv/bin/python collector/chain_collector.py --tickers TSLA  # subset
.venv/bin/python collector/chain_collector.py --source etrade # stub, not implemented yet
```

### Data sources (pluggable)

| Source | Status |
| --- | --- |
| `yahoo` (default) | Implemented. Reuses the cookie/crumb and v7 options code in `option_analysis.py`. |
| `etrade` | Implemented in `collector/etrade_client.py` (OAuth 1.0a, HMAC-SHA1). `--env sandbox` (default; canned test data from `apisb.etrade.com`, written to `data/chains_sandbox/`) or `--env prod` (`api.etrade.com`, written to `data/chains_etrade/`, never into the Yahoo folder `data/chains/`). Not used by the launchd schedule yet. |

CSV columns added for multi-source data: `source` (`yahoo` / `etrade`) and `quote_time_utc` (E*TRADE's per-option quote timestamp; empty for Yahoo). An existing file with the older 17-column header is rewritten once with the new header the next time it is appended to. E*TRADE does not return a last-trade time, so `last_trade_utc` / `last_trade_et` are empty for E*TRADE rows.

**E*TRADE credentials (never in files, never printed or committed).** The consumer key/secret live in the macOS login Keychain (generic passwords, account `optionanalysis`): `etrade-consumer-key`, `etrade-consumer-secret`, `etrade-sandbox-consumer-key`, `etrade-sandbox-consumer-secret`; the environment variables `ETRADE_CONSUMER_KEY` / `ETRADE_CONSUMER_SECRET` (prod) and `ETRADE_SANDBOX_CONSUMER_KEY` / `ETRADE_SANDBOX_CONSUMER_SECRET` are the fallback. OAuth tokens are stored in Keychain items `etrade-<env>-request` and `etrade-<env>-access`. Keychain writes go through `security -i` with hex-encoded values, so secrets never appear in a process argument list.

**Daily authorization.** E*TRADE access tokens expire at midnight US Eastern and go inactive after 2 hours without a request. Each run calls `renew_access_token` first (this reactivates an idle token). After midnight ET a new browser sign-in is required:

```zsh
.venv/bin/python collector/chain_collector.py authorize --env prod      # prints the authorize URL (request token is valid 5 minutes)
# open the URL, sign in, click Accept, copy the verification code shown on that page (NOT the 6-digit sign-in security code), then:
.venv/bin/python collector/chain_collector.py authorize --env prod --verifier CODE
.venv/bin/python collector/chain_collector.py status --env prod         # credential/token status, no secrets
.venv/bin/python collector/chain_collector.py --source etrade --env sandbox --force --tickers TSLA
```

The OAuth token legs use `requests-oauthlib` (`OAuth1Session`, as in E*TRADE's own Python sample and pyetrade; in `requirements.txt`), with the built-in HMAC-SHA1 signer as a fallback when it isn't installed. The authorize URL carries the request token exactly as E*TRADE returned it (`...&token=<request token>`), not percent-encoded a second time. `authorize` prints a non-secret fingerprint of the request token (first 4 characters and length) when it is created and when it is used.

If the token is missing, expired or rejected, a collection run logs `needs a new authorization`, writes nothing and exits with code **3** (exit codes: 0 ok/skipped, 1 source unavailable, 2 some tickers failed, 3 E*TRADE needs authorization).

**First live prod comparison (2026-12-10, 10:43 ET, 12 tickers).** E*TRADE wrote 2,248 rows (about 374 KB, 38 s, 48 API calls = 4 per ticker: quote, expiration dates, 2 chains; no 429s) against Yahoo's 1,965 rows (about 377 KB, 32 s). Every contract's expiry label matched its OSI symbol, all strikes were inside +/-20% of spot, and there were no duplicates. About 97% of rows had bid>0 and ask>0 for both sources, and 100% of rows within +/-5% of spot did. E*TRADE returns a fuller chain (283 extra in-window contracts that Yahoo omits, all with a two-sided quote). **Freshness:** E*TRADE option quotes carry a per-contract `timeStamp` that lagged the request by exactly 15 minutes, i.e. delayed data (the equity quote says `quoteStatus: INDICATIVE_REALTIME`, the chain says `quoteType: INVALID`); E*TRADE's docs say real-time data requires the Market Data Agreement. The `quote_time_utc` column records this per contract. Yahoo's own timestamps are last-trade times, not quote times.

**Sandbox is canned data.** `apisb.etrade.com` returns fixed sample data that ignores the requested symbol and expiration: a quote for GOOG from 2012 (spot 577.51), expirations from 2012–2015, and a single AAPL option pair expiring 2013-03-22. So in sandbox the collector uses the listed (past) weekly expirations, records the expiration the chain response actually returned (`SelectedED`, falling back to the OSI key), and logs a warning for each. Judge the sandbox output by shape, not values. A sandbox run is enough to prove the OAuth, endpoint and mapping plumbing, not the data.

**Endpoint mapping.** Spot = `market/quote/{symbol}` `All.lastTrade`. Expirations = `market/optionexpiredate?expiryType=ALL`, then the same "next 2 weekly (Friday, or the actual holiday expiry)" rule as Yahoo. Chain = `market/optionchains` per expiration (`chainType=CALLPUT`, `priceType=ALL`, `includeWeekly=true`), filtered locally to ±20% of spot. IV = `OptionGreeks.iv`; contract symbol = `osiKey` without the padding dashes.

### Schedule (launchd LaunchAgent)

Template: `collector/launchd/com.razrman.optionchains.plist`, installed at `~/Library/LaunchAgents/com.razrman.optionchains.plist`. launchd uses the Mac's local time, which is Pacific (`America/Los_Angeles`); Pacific and Eastern change DST on the same dates, so ET is always PT + 3 h.

| ET | 9:45 | 10:30 | 11:30 | 12:30 | 13:30 | 14:30 | 15:30 | 15:55 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PT (plist) | 6:45 | 7:30 | 8:30 | 9:30 | 10:30 | 11:30 | 12:30 | 12:55 |

Monday–Friday (40 calendar entries). `RunAtLoad` is false. launchd stdout/stderr go to `data/chains/launchd.out.log` / `launchd.err.log`.

```zsh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.razrman.optionchains.plist   # load
launchctl print gui/$(id -u)/com.razrman.optionchains                                    # status
launchctl bootout gui/$(id -u)/com.razrman.optionchains                                  # unload
```

A LaunchAgent runs only while John is logged in. If the Mac is asleep at a scheduled time, launchd runs the missed job once on wake.

## Historical options test with Databento (`collector/databento_probe.py`)

E*TRADE and Yahoo have no historical option data (see `collector/etrade_history_probe.py`), so history has to be bought. This script tests Databento's OPRA.PILLAR dataset (consolidated NBBO from all US option exchanges).

* **Key:** Keychain item `databento-api-key` (account `optionanalysis`), falling back to `DATABENTO_API_KEY`. Store with `databento_probe.py --store-key FILE`. The key is never printed.
* **Which schema:** `cbbo-1m` (consolidated best bid/offer, one record per minute that had a quote or trade update, $2/GB) is the right one for hourly bid/ask: take the last record at or before each snapshot time (forward-filled). `ohlcv-1h` is trades only (no bid/ask, contracts with no trades in the hour have no bar) and costs $600/GB, so it is a poor fit; `cbbo-1s` is 60x the records for nothing we need; `cmbp-1` ($0.16/GB) is every quote update, far larger. `cbbo-1m` also carries the last trade price and its time. It has no volume, open interest or IV (those columns stay empty; open interest would come from the `statistics` schema).
* **Cutting cost:** the request takes explicit raw OSI symbols (up to 2,000 per request), so only the chosen strikes/expirations are billed. The script gets each week's instrument definitions (parent symbol `TICKER.OPT`, one day per ticker per week, about 2 MB, a cent), picks calls and puts within +/-20% of the prior close and the next 2 weekly expirations per day, and requests only those symbols for the regular session.
* **Always prices first:** `metadata.get_cost` (free) is called for every request and the run refuses to download above `--max-cost` (default $5). Raw files are cached in `data/databento/raw/`, so re-runs do not pay twice.
* **Output:** `data/chains_databento/<date>/<TICKER>.csv` with the collector's columns (`source=databento`, `quote_time_utc` = the cbbo record time), one row per contract at 9:45, 10:30, 11:30, 12:30, 13:30, 14:30, 15:30, 15:55 ET. Spot is approximated from Yahoo 1-hour bars; `--schema ohlcv-1h|both` also writes trade bars to `data/chains_databento_ohlcv1h/`.
* **Commands:** `--check` (key and dataset ranges, free), `--estimate-only` (prices the full year x 12 tickers x both schemas from sampled weeks), `--date 2026-12-04 --tickers TSLA --schema cbbo-1m` (test pull), `--selftest` (offline).

* **Measured (2026-12-10):** one TSLA day (2026-12-04, 228 contracts, 2 expirations) = 82,477 cbbo-1m records (6.6 MB, $0.012) vs 9,718 ohlcv-1h bars ($0.30); instrument definitions about $0.006 per ticker-week. Full job (251 trading days x 12 tickers, SPCX from 2026-06-16), from 4 sampled weeks per ticker scaled up: cbbo-1m about 17 GB / **$32** + definitions $4 = about **$36**; ohlcv-1h about 1.1 GB but **$638** at $600/GB. The Standard plan ($199/month) includes the last 12 months of cbbo-1m and all L0 data (definitions, ohlcv), and get_cost reflects plan discounts, so the plan only pays off if both schemas are wanted or the pull is repeated.
* **TSLA year pull (done 2026-12-10):** 2025-12-10..2026-12-09, cbbo-1m, estimate $3.87; all 251 trading days written to `data/chains_databento/<date>/TSLA.csv` (464,360 rows, 7,796 contracts, 54 expirations, 2 expirations every day, 87 MB), raw cache 514 MB in `data/databento/raw/cbbo-1m/` (53 weekly files + the earlier one-day test). Downloads are written to `*.part` and renamed when complete, and cached raw files covering a chunk (including a single-day file inside a week) are reused, so a re-run after an interruption buys nothing it already has. Spot: Yahoo 1-hour bars where available, otherwise that day's Yahoo close.

## Strategy back-test (`backtest/strategy_backtest.py`)

Replays the weekly covered-call rules on the cached Databento snapshots (`data/chains_databento/`) and, if a broker history TSV is given, compares week by week with the actual trades. Rules: sell next week's Friday call on Wednesday ~10:30 ET (Thursday variant) at the first listed strike >= 1.05 x spot that passes the quote-quality test; on the sale weekday of the expiry week buy back at the ask and re-sell if the call mid is under $0.50; stop at 15:55 when the ask is >= 180% of the sale price and spot is above the strike (README breakeven variant also run); hold to expiry otherwise, ITM expiry bought back at the 15:55 ask. Fills at the bid (variant: mid - $0.05), commissions/fees modelled on the broker history. Writes CSV, JSON and markdown to `reports/` (git-ignored because it contains personal trades).

```
.venv/bin/python backtest/strategy_backtest.py --data data/chains_databento --history history/trades_2026.tsv --out reports
```

### Momentum filter study (`backtest/momentum_filter_study.py`)

Diagnoses which weeks were sold or skipped (momentum signals at the Wednesday 10:30 sale point: 3/5/10-day return, price vs 10/20-day MA, RSI14, prior-week gain, realized vol; Yahoo daily closes cached in `reports/`), then re-runs the strategy with "uptrend -> sit out" filters (`run_strategy(..., skip=fn)`) on both the stop+roll and hold-only bases, with an H1/H2 fit-and-test. Long-call trades are excluded from all labels and P&L. Outputs `reports/momentum_*.csv|md|json` and `long_call_trades.csv` (git-ignored).

### Thursday / Wednesday 10:00 ET hold-to-expiry (`backtest/thursday_1000_hold.py`)

Sells 5 contracts at the first strike >= 1.05 x spot at 10:00 ET every Thursday (Wednesday variant too) for the next week's expiry and lets the previous call expire (no stops, no rolls). 10:00 quotes are the last cbbo-1m record at or before 10:00 ET from the cached raw files, extracted into `reports/cbbo_10et/quotes_1000et.csv`; the 10:00 spot is Yahoo 1-hour bars interpolated (same method as the snapshot CSVs). Outputs `reports/thu1000_*` (git-ignored).

### Assignment account (`backtest/assignment_account.py`)

Assignment version of the Thursday / Wednesday 10:00 ET hold-to-expiry runs: an ITM call means the 500 covered shares are called away at the strike and bought back at the next session's open (Yahoo open) or at the expiry close. Starts with 1,000 shares and $0 cash and tracks share value, cash and total account value weekly against buy-and-hold (`reports/assignment_weekly_accounts.csv`, `reports/assignment_summary.json`, git-ignored). Daily Yahoo open/close cached in `reports/tsla_daily_ohlc.csv`.

### Wednesday breakeven buyback (`backtest/wednesday_breakeven_buyback.py`)

On the Wednesday of expiry week, if TSLA spot >= strike + premium received, buy the expiring call back at the ask (10:00 ET; sensitivity 15:55). Spot is put-call parity from the cached option quotes at that minute. Outputs `reports/wed_breakeven_*` (git-ignored).

### Strike distance: 104% and sweep (`backtest/strike_distance_sweep.py`)

John: "How about trying 104%". Plain 10:00 ET hold-to-expiry rule (5 contracts, 1,000 shares, no stops, no buybacks), strike = first listed strike at or above X% of spot passing the quote-quality check, Wednesday and Thursday sales, X in 103, 104, 105, 106, 107, 108, 110. Reuses `thursday_1000_hold.run` (by setting `th.OTM`) and `assignment_account` (account vs buy-and-hold, Monday-open rebuy). Cached data only. Outputs: `reports/strike_sweep_trades.csv`, `reports/strike_sweep_summary.json`.

### Fear/greed-adjusted strike (`backtest/fg_indicator.py`, `backtest/fg_strike_rule.py`)

John: "possibly looking at the momentum and vary the OTM higher when fear greed is substantially above 50". `fg_indicator.py` rebuilds the 0-100 momentum / fear-&-greed score of `option_analysis.py` as of each Wednesday/Thursday 10:00 ET sale, using only data available then: Yahoo daily closes before the sale day (2-year free Yahoo chart history saved in `reports/fg/`) plus the 10:00 spot as the current price. The put/call volume and open-interest components (10% of the weight) are not in the cached data and are dropped, with the other weights renormalized; ATM IV is computed from the cached 10:00 cbbo quotes. A price-only score (no IV) is also stored.
`fg_strike_rule.py`: base strike 104%; if F&G >= T use H, grid T in {60, 65, 70, 75}, H in {106, 107, 108, 110}; two-tier (>=60 -> 106%, >=75 -> 108%); optional variant also using 103% when F&G <= 40. Compared with fixed 103/104/105%, bid and mid, windows A (Jan 7-Oct 23), full year, H1 (to Jun 7) and H2 (from Jun 8). Outputs: `reports/fg/`.

## High-fear: widen or sit out (Dec 2026)

Question: were the big losing weeks sold in high-fear weeks (low fear/greed score), and does widening the strike or skipping the sale in those weeks help? Plain 10:00 ET hold-to-expiry rule, 5 contracts, 1,000 shares, base strike 104%, bid fills.

- `backtest/fear_widen_skip.py` runs the grid (widen F&G <= L to H%, skip F&G <= L, 5-day-drop trigger widen/skip, combined with the high-greed idea) for Wednesday and Thursday over the 2026 option year, with H1/H2 splits at Jun 8 and an account vs buy-and-hold series (Monday-open rebuy).
- `backtest/build_2025_cache.py` builds 10:00/09:45/10:30/15:55 ET quote caches for the prior year from the cached Databento cbbo-1m raw files (`collector/databento_probe.py --start 2024-12-10 --end 2025-12-09 --schema cbbo-1m --tickers TSLA --max-cost 10`; about $3.90 including definitions; the 2024-25 market holidays were added to the probe's HOLIDAYS list).
- `backtest/fear_oos_2025.py` is the out-of-sample test: the same rules on Dec 10 2024 - Dec 9 2025, nothing re-tuned, merged with the 2026 cache so December 2025 sales settle on real quotes.
- `backtest/fear_permutation_check.py` compares widening on low-fear weeks against widening the same number of randomly chosen weeks.
- `backtest/fear_recovery_study.py` is the price-only "V recovery" check (return to the next Friday, share closing above 104/105%, max run-up) for 2022-2024, 2025 and 2026; `backtest/fear_prior_year_bs.py` is the earlier Black-Scholes approximation, superseded by the real 2025 data.

Findings: strong in 2026 (42 of 42 grid rules on Wednesday and 38 of 42 on Thursday beat fixed 104%), mostly not in 2025 (8 of 42 and 12 of 42). The round rule F&G <= 40 -> 107% is noise out of sample; skipping after a -5% week loses money in 2025. F&G <= 45 widen/skip helps in both years but mainly in the second half of 2025, when every wider strike did better. Low fear shows a modest mean-reversion tendency in prices (2022-24 and 2026, not 2025). Treat any of these rules as overfit.

## Friday afternoon buyback (Dec 2026)

John: "What if I did a buyback of the option on Friday afternoon instead of just letting them expire." Base: sell 5 calls at 104% (also 105%) at 10:00 ET each Wednesday (also Thursday), 1,000 shares. Both cached years.
- A: let it expire; if ITM the 500 shares are called away at the strike and rebought at the next session's open. B: same, rebuy at the expiry-day close.
- C: buy back every call on expiry day at the ask (OTM and ITM), 13:00 / 14:00 / 15:00 / 15:30 / 15:55 ET. D: buy back only if the stock is at or above strike minus $1 at that time.
- `backtest/build_friday_cache.py` extracts the afternoon quotes from the cached raw cbbo-1m files (no download) into `reports/friday/quotes_friday.csv`; `backtest/friday_buyback.py` runs the comparison; `backtest/friday_week_detail.py` and `backtest/friday_weekend_gaps.py` give the per-week and weekend-gap detail.
- Option-only P&L for A and B settles an ITM call at intrinsic on the official close (so A and B have the same option-only P&L and differ only in the account). Earlier sections settled ITM calls at the 15:55 ask, so those totals differ by the spread.

## After a losing week (Dec 2026)

The week after a losing week, widen to 106/107/108/110% or skip. Two signals, both known at the sale moment: S1 = the most recent call that has already expired (sold two weeks earlier) lost; S2 = the still-open call sold last week is ITM at the sale moment. "One week" and "until a 104% week wins" variants. Script: `backtest/after_losing_week.py`; outputs in `reports/afterloss/`.
