# Every other Wednesday, 8 contracts, held to expiry (wed_biweekly8.py)

Script: `backtest/wed_biweekly8.py` (run from the project root: `.venv/bin/python backtest/wed_biweekly8.py`).

Rule (John): every other Wednesday at 10:00 ET (next trading day if Wednesday is a holiday: Dec 25 2024 -> Dec 26, Jan 1 2025 ->
Jan 2) sell 8 TSLA calls at the bid, strike = first listed strike >= 104% of spot, expiring the Friday of the following week
(~9 days out). Hold to expiry: OTM -> keep the premium; ITM (expiry close above strike) -> bought back at the expiry-day
15:55 ask, as in biweekly_monday.py. The next batch is sold on the Wednesday after the previous expiry, so batches never
overlap (checked: 0 overlaps). Cash income only, 8 of 10 lots of shares covered, no reinvestment.

Phases (starting offsets, reported as a low-to-high range, not two strategies): A = first Wednesday in the data (Dec 11 2024),
B = one week later (Dec 18 2024). Fills: primary bid/ask (sell at bid, ITM buyback at ask); sensitivity = both at mid.
Open batches at the end are marked at the Dec 9 2026 15:55 ask (mid in the mid run): A sold Dec 9 2026 (exp Dec 18),
B sold Dec 2 2026 (exp Dec 11).
Years and months are by SALE date. The Dec 2024 stub (A: 2 cycles, B: 1) is shown separately; 2025+2026 is the two-year total.
Drawdown = on cumulative P&L ordered by the date the cycle closes (expiry, or Dec 9 for open).
Fees: strategy_backtest.sell_net / buy_cost, qty 8.
Data: existing Databento OPRA cbbo-1m cache reports/y2025/quotes_merged.csv, Yahoo hourly spots. No new data bought.

Files: wed_biweekly8_trades.csv (phase, fill_type columns), summary.json (per phase/fill stats, monthly, ranges).

## Totals (net option P&L)

| Period (sale year) | Bid/ask: A | Bid/ask: B | Bid/ask range | Mid: A | Mid: B | Mid range |
|---|---|---|---|---|---|---|
| 2024_stub | +14789 | +9914 | +9914 to +14789 | +14889 | +9974 | +9974 to +14889 |
| 2025 | +6453 | +34981 | +6453 to +34981 | +12273 | +41701 | +12273 to +41701 |
| 2026 | +24710 | +37219 | +24710 to +37219 | +28598 | +41323 | +28598 to +41323 |
| 2025_2026 | +31163 | +72200 | +31163 to +72200 | +40871 | +83024 | +40871 to +83024 |
| all | +45952 | +82115 | +45952 to +82115 | +55760 | +92998 | +55760 to +92998 |

## Cycles won / lost, avg premium, max drawdown (bid/ask)

| Period | Phase | Cycles | Won | Lost | Avg net premium/cycle | Max drawdown (trough; peak) |
|---|---|---|---|---|---|---|
| 2025 | A | 26 | 18 | 8 | 6116 | 35715 (2025-09-12; 2025-07-03) |
| 2025 | B | 27 | 24 | 3 | 6060 | 68556 (2025-09-19; 2025-04-17) |
| 2026 | A | 25 | 22 | 3 | 3981 | 25451 (2026-05-08; 2026-04-24) |
| 2026 | B | 24 | 19 | 5 | 4334 | 28022 (2026-05-29; 2026-04-02) |
| 2025_2026 | A | 51 | 40 | 11 | 5070 | 35715 (2025-09-12; 2025-07-03) |
| 2025_2026 | B | 51 | 43 | 8 | 5248 | 68556 (2025-09-19; 2025-04-17) |

## 5 worst cycles (bid/ask)

- Phase A: sold 2025-09-03 exp 2025-09-12 K350 -34923; sold 2026-04-29 exp 2026-05-08 K390 -25451; sold 2026-11-25 exp 2026-12-04 K380 -18691; sold 2025-04-16 exp 2025-04-25 K260 -14011; sold 2025-03-19 exp 2025-03-28 K242.5 -13651
- Phase B: sold 2025-09-10 exp 2025-09-19 K365 -47451; sold 2025-05-07 exp 2025-05-16 K290 -44011; sold 2026-04-08 exp 2026-04-17 K372.5 -20635; sold 2025-04-23 exp 2025-05-02 K265 -15411; sold 2026-08-12 exp 2026-08-21 K345 -13435

## Monthly P&L by sale month (bid/ask; mid in brackets)

| Sale month | A bid/ask (mid) | B bid/ask (mid) |
|---|---|---|
| 2024-12 | +14789 (2 cyc) [+14889] | +9914 (1 cyc) [+9974] |
| 2025-01 | +5584 (2 cyc) [+5964] | +25223 (3 cyc) [+25443] |
| 2025-02 | +12349 (2 cyc) [+12449] | +11389 (2 cyc) [+11469] |
| 2025-03 | -6016 (2 cyc) [-4956] | +14189 (2 cyc) [+14269] |
| 2025-04 | -8827 (3 cyc) [-7407] | -8542 (2 cyc) [-6782] |
| 2025-05 | +12549 (2 cyc) [+12649] | -37816 (2 cyc) [-36116] |
| 2025-06 | +11589 (2 cyc) [+11689] | +12229 (2 cyc) [+12629] |
| 2025-07 | -4336 (2 cyc) [-3876] | +13144 (3 cyc) [+13244] |
| 2025-08 | +3544 (2 cyc) [+3964] | +6749 (2 cyc) [+6829] |
| 2025-09 | -33853 (2 cyc) [-33193] | -39816 (2 cyc) [-38676] |
| 2025-10 | +23823 (3 cyc) [+24343] | +16549 (2 cyc) [+16649] |
| 2025-11 | -3696 (2 cyc) [-3396] | +8784 (2 cyc) [+9364] |
| 2025-12 | -6256 (2 cyc) [-5956] | +12898 (3 cyc) [+13378] |
| 2026-01 | +9069 (2 cyc) [+9309] | +10989 (2 cyc) [+11129] |
| 2026-02 | +7869 (2 cyc) [+8149] | +8149 (2 cyc) [+8209] |
| 2026-03 | +6229 (2 cyc) [+6309] | +7589 (2 cyc) [+7689] |
| 2026-04 | -18541 (3 cyc) [-17993] | -14280 (2 cyc) [-13916] |
| 2026-05 | +10269 (2 cyc) [+10389] | -13741 (2 cyc) [-12701] |
| 2026-06 | +9229 (2 cyc) [+9329] | +7629 (2 cyc) [+8049] |
| 2026-07 | +11429 (2 cyc) [+11529] | +7698 (3 cyc) [+8178] |
| 2026-08 | +2664 (2 cyc) [+3124] | -9160 (2 cyc) [-8144] |
| 2026-09 | -6349 (3 cyc) [-5749] | +9269 (2 cyc) [+9369] |
| 2026-10 | +7109 (2 cyc) [+7209] | +10509 (2 cyc) [+10629] |
| 2026-11 | -15616 (2 cyc) [-14596] | +8949 (2 cyc) [+9129] |
| 2026-12 | +1349 (1 cyc) [+1589] | +3618 (1 cyc) [+3702] |

## Data notes
- No missing quotes: every sale used the 10:00 snapshot and every ITM expiry-day buyback had a 15:55 quote. All spots from Yahoo hourly.
- Holiday-shifted sale days: Dec 26 2024 (phase A), Jan 2 2025 (phase B). Several expiries fall on a Thursday (Friday holiday), so those cycles are 8 days long.
