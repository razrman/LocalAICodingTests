# OptionAnalysis

Python option analysis for covered calls, with an optional LEAP diagonal (poor-man's covered call) mode.

- **Default: covered call.** You own 100 shares per contract and sell short-dated OTM calls against them.
- **`--leap`: LEAP diagonal.** The long side is an ITM LEAP call instead of shares. The LEAP chain is only fetched in this mode. (John's retirement account doesn't allow LEAPs to back covered calls, so this mode is off by default.)

The short legs use Friday expirations, sold on the Wednesday or Thursday of the prior week. For each leg the script shows the three possible outcomes at expiration with model probabilities, a scenario table, and payoff charts.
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
python option_analysis.py --ticker AAPL --itmleap 0.8 --weeklyotm 1.04 --leapyear 2028 --leapmonth 12 --contracts 5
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

## Schedule: Friday expirations, sold the prior week

- Only **Friday** expirations are used. If Yahoo lists no Friday in a week but lists a **Thursday**, that Thursday is used and marked "holiday-shortened week". On TSLA this happens for Dec 24, 2026 (Christmas is Friday Dec 25) and Dec 31, 2026 (New Year's Day is Friday Jan 1). Monday and Wednesday expirations are skipped.
- Each leg is sold on the **Wednesday** (`--sell-day wed`, default) or **Thursday** (`--sell-day thu`) of the week before the expiration week. That's 9 days (Wednesday) or 8 days (Thursday) before a Friday expiration.
- A weekly expiration whose sell date is before today is skipped. For example, on Tue Dec 8 the Fri Dec 11 expiration is skipped because its sell date, Wed Dec 2, has passed.
- The next `--weeks` (default 5) remaining weekly expirations become the legs.
### Premiums: live for leg 1, estimated at sell time for later legs

John noticed that the earlier 5-week total (about $29,000) was far above the roughly $2,000 per week he actually gets. The cause: legs 2–5 were priced with **today's** quotes for expirations 2–6 weeks out, but each of those calls is really sold on its own sell day, about 8–9 days before expiry.

- **Leg 1** (the next weekly expiration whose sell day is today or later this week) uses the **live quote** (mid and bid).
- **Legs 2 onward** are **estimated at sell time (today's spot/IV)** with Black-Scholes:
  - Time: from 4:00 PM ET on that leg's sell day to 4:00 PM ET on its expiration, i.e. (expiry − sell date) calendar days. That's 9 days for a Wednesday sale of a Friday expiration, and 8 days for a holiday-shortened Thursday expiration.
  - Strike: the listed OTM strike nearest `spot × weeklyotm` (default 1.04). A tie goes to the higher strike.
  - Spot: today's spot. r: `--rate` (default 4%).
  - IV: the **lower** of (a) that leg's own expiration chain IV at that strike (solved from today's mid) and (b) leg 1's IV at its strike. Lower IV gives a lower premium, so this is the conservative choice. The output prints both candidates and which one was used.
  - Bid-equivalent: the estimate × leg 1's live bid/mid ratio.
- **Sanity check:** for leg 1, the Black-Scholes value at its own sell-time horizon is printed next to the live mid. For each later leg, the estimate is printed next to the live mid of leg 1's near-term (~9-day) call at the target strike. A deviation of more than 50% prints a warning.

### Weekly income

A **Weekly income** table lists each leg's sell day, expiration, strike, days sell→expiry, premium per share, income for the position (mid and bid-equivalent) and the source (live quote or estimated at sell time). Below it is the **average weekly income**, which can be compared directly with a typical weekly premium. The contracts count is printed in the header (default **5 contracts = 500 shares**).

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
- T is each leg's own holding period: from 4:00 PM ET on its **sell day** to 4:00 PM ET on its expiration (~8–9 days), for every leg. For leg 1 the premium is the live quote, which is priced over now→expiry; if the sell day is tomorrow, that's one day longer, so leg 1's risk-neutral EV can be slightly positive.
- The **1-sigma expected move** is `spot * σ * √T`, and the lognormal ±1σ range `spot * exp(±σ√T)` is also shown.
- The **risk-neutral expected short-leg P/L** is `P - e^{rT} * BS_call`. It's about $0 by construction, because the premium is roughly the risk-neutral value of the expected payoff. Treat it as a pricing check, not a forecast.

**Scenario table** at spot −5%, K, K + P/2, K + P, spot +5%, +10%, +15% (prices within 0.5% of spot are merged into one row):
- Short-leg P/L: `(P - max(S - K, 0)) * 100 * C`.
- Covered call: share P/L `(S - spot) * 100 * C`, combined = short + shares. Above K the combined result is flat at `(K - spot + P) * 100 * C`, the capped maximum.
- LEAP mode: LEAP value change = Black-Scholes value of the LEAP at the scenario price, with its time to expiration reduced by the time from now to the short expiration, minus the LEAP's Black-Scholes value now. Both use the IV solved from the LEAP's mid. Because the LEAP's delta is below 1, the combined result can drift down as the stock rises far above K.

**Summary:** a table per leg of the zone probabilities, 1σ move and risk-neutral EV, plus the average probabilities and the sum of the risk-neutral EVs.

**Charts** (`--chart`, default on; `--no-chart` disables) are saved to `output/` next to the script:
- `payoff_leg1_<mode>.png`: leg 1.
- `payoff_all_legs_<mode>.png`: a grid of all legs.

`<mode>` is `covered_call` or `leap`. Each chart plots the short-call P/L and the combined P/L against the underlying at expiration. The zones are shaded green, yellow and red and labeled with their probabilities. Dotted vertical lines mark spot, K and K+P.

![Leg 1 covered call payoff](docs/payoff_leg1_covered_call.png)

### Result on Dec 8, 2026 (TSLA, after the close, covered-call mode, Friday schedule, 5 contracts)

Spot $364.70, target strike 1.04 × spot = $379.29 → $380.

```text
Weekly income (5 contracts, if the short call expires worthless):
  Leg  Sell on      Expires       Strike Days  Premium/sh  Income (mid)  Income (bid)  Source
    1  Wed Dec 09  Fri Dec 18     380    9        7.03        $3,512        $3,500  live quote
    2  Wed Dec 16  Thu Dec 24     380    8        5.17        $2,584        $2,575  estimated at sell time (today's spot/IV)
    3  Wed Dec 23  Thu Dec 31     380    8        4.71        $2,353        $2,345  estimated at sell time (today's spot/IV)
    4  Wed Dec 30  Fri Jan 08     380    9        5.28        $2,641        $2,632  estimated at sell time (today's spot/IV)
    5  Wed Jan 06  Fri Jan 15     380    9        5.12        $2,558        $2,549  estimated at sell time (today's spot/IV)
  Average weekly income: $2,730 mid, $2,720 bid-equivalent (5 contracts)
```

5-week total: **$13,649** mid (was $29,412 when every leg used today's longer-dated quote), 7.5% of the $182,350 share cost basis (500 shares). Average zone probabilities: Zone 1 worthless 71.5%, Zone 2 partial 6.0%, Zone 3 called away / opportunity cost 22.5%.

Compared with John's roughly $2,000 per week, the average of $2,730 is still about 36% higher. Likely reasons:
- **Strike distance.** The default target is 4% OTM ($380, 4.2% above spot). With `--weeklyotm 1.055` the legs use the $385 strike (5.6% OTM), and the average falls to **$2,071** mid / $2,034 bid-equivalent, close to $2,000. With `--weeklyotm 1.07` ($390, 6.9% OTM) it's $1,521.
- **Leg 1 is a live quote with 10 days to expiry** (today is Tuesday; it would be sold Wednesday). Its Black-Scholes value at 9 days is $6.43 vs the live $7.03 (−8%). Leg 1 alone is $3,512.
- **Holiday weeks** (Dec 24, Dec 31) have only 8 days sell→expiry, so their estimates are lower.
- Later legs use the lower chain IV of their own expiration (47–50% vs leg 1's 53.6%), which already trims them.
- If the ~$2,000 is net of buybacks (rolling before expiry) rather than the full premium kept at expiry, it would be lower than the gross premium shown here.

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
