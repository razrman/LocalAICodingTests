# Wednesday 104% weekly, 5 contracts: roll for a credit instead of the expiry buyback (wed_roll_credit.py)

Script: `backtest/wed_roll_credit.py` (`.venv/bin/python backtest/wed_roll_credit.py` from the project root). Files: `chains.csv` (one row per chain, bid and mid), `rolls.csv` and `skipped_wednesdays.csv` (local; the same rows are in `summary.json` under `roll_events` / `skipped`), `summary.json`.

## Rule
Baseline = oos_trades.csv `Wednesday | bid | fixed 104%` rebuilt with the same engine (Wednesday 10:00 ET, holiday -> previous trading day, 5 calls at the bid, first listed strike >= 104% of spot, Friday of the following week, ITM at the expiry close -> bought back at the 15:55 ask, open at the end marked at the Dec 9 2026 15:55 ask). **Baseline check: all 105 rows match the file exactly (max |diff| per row $0.00); $29,399 for 2025 expiries and $43,249 for 2026 expiries.**

Roll: on the expiry day at the 15:55 snapshot, a position whose expiry close is above its strike (same ITM test as the baseline) is bought back at the ask and, in the same snapshot, the same number of calls is sold at the bid at the 1-week-later expiry, at the highest listed strike >= the old strike with bid(new) - ask(old) >= 0. If none: 2-week expiry (not in the cache, see data gaps). If none: close at the ask for the loss. A rolled position is tested again at its new expiry, no limit on rolls. A chain (original sale + all rolls + final expiry/close) is one result. Cap: never more than 10 contracts open; on a Wednesday the sale is min(5, 10 - open) contracts, shortfalls are skipped and logged. Open at the end: marked at the Dec 9 2026 15:55 ask. Fees: sell_net / buy_cost on every leg.

Grouping: main tables group each chain by the year/month of its FINAL expiry/close (this is what the $29,399 / $43,249 baseline numbers use); a second table groups every cash flow (premium in, buyback out) by the month it happens. Same grouping for the baseline in both. Drawdown: cumulative chain P&L ordered by chain end date. Mid sensitivity: everything (sale, buyback, credit test) at mid.

## Totals (bid/ask fills)

| Period (by chain end) | Baseline | Roll for credit | Difference |
|---|---|---|---|
| 2024 | +10018 | +10018 | +0 |
| 2025 | +29399 | +29261 | -138 |
| 2026 | +43249 | +82333 | +39084 |
| 2025 + 2026 | +72649 | +111594 | +38945 |

| 2025 + 2026 | Baseline | Roll |
|---|---|---|
| Chains / trades | 103 | 82 |
| Won | 84 | 75 |
| Lost | 19 | 7 |
| Avg win | 3212 | 3436 |
| Avg loss | -10378 | -20869 |
| Worst chain | -29657 | -36984 |
| Max drawdown | 60471 | 69678 |
| Drawdown trough (peak) | 2025-09-19 (2025-04-17) | 2025-09-19 (2025-04-04) |

## Totals (mid fills)

| Period | Baseline | Roll | Difference |
|---|---|---|---|
| 2025 | +37212 | -35086 | -72298 |
| 2026 | +48294 | +86149 | +37855 |
| 2025 + 2026 | +85506 | +51063 | -34443 |

Max drawdown (2025 + 2026): baseline 55646, roll 96790. Mid roll counts: 59 rolls, longest chain 14.3 weeks / 13 rolls (sold 2025-09-10, net -47255), 33 Wednesdays skipped.

## Monthly P&L (bid/ask)

By chain end month, and (right) by month the cash flows happen.

| Month | Base (end) | Roll (end) | Base (cash) | Roll (cash) |
|---|---|---|---|---|
| 2024-12 | +10018 | +10018 | +22136 | +22136 |
| 2025-01 | +19754 | +21754 | +15183 | +17183 |
| 2025-02 | +17961 | +17961 | +14836 | +14836 |
| 2025-03 | +5408 | +13940 | +5108 | +17154 |
| 2025-04 | +4530 | +7636 | +6076 | +12597 |
| 2025-05 | -31027 | -40180 | -32724 | -48806 |
| 2025-06 | +14861 | +14861 | +14886 | +14886 |
| 2025-07 | +3033 | +10340 | +5505 | +11208 |
| 2025-08 | +11080 | +10120 | +6433 | +7077 |
| 2025-09 | -48993 | -64819 | -46044 | -61869 |
| 2025-10 | +24808 | +24808 | +25233 | +25233 |
| 2025-11 | +13583 | +12840 | +10733 | +13655 |
| 2025-12 | -5599 | +0 | -3402 | +4845 |
| 2026-01 | +12308 | +18621 | +12536 | +12536 |
| 2026-02 | +12711 | +12711 | +10011 | +10011 |
| 2026-03 | +9037 | +9037 | +8637 | +8637 |
| 2026-04 | -6907 | +5990 | -2210 | +8513 |
| 2026-05 | -17327 | -13198 | -20474 | -10895 |
| 2026-06 | +11411 | +11741 | +10536 | +7590 |
| 2026-07 | +15983 | +15983 | +15958 | +15958 |
| 2026-08 | -8413 | -16520 | -8063 | -12594 |
| 2026-09 | +8542 | +10716 | +10253 | +8852 |
| 2026-10 | +5445 | +11645 | +2583 | +8783 |
| 2026-11 | +9037 | +9037 | +11511 | +11511 |
| 2026-12 | -8577 | +6571 | -12573 | +2574 |

Cash-flow grouping totals differ from end-month grouping only in timing (a chain's premium is counted when received).

## Rolls and chains (bid/ask)

- Chains: 84 (baseline: 105 trades; the difference is the 21 Wednesdays skipped by the cap). Rolls: 34 (all 1-week; 0 two-week). Chains with at least one roll: 16. Max rolls in a chain: 5.
- Longest chain: sold 2025-11-19, ended 2026-01-02, 6.3 weeks, 5 rolls, net +6087 (expired-after-roll). Two chains (Nov 19 and Nov 26 2025) rolled in step through the Dec 2025 rally.
- Chains that still ended in a loss: 7 (baseline: 19 losing trades). 7 were closed at the ask with no roll available; 2 chains are open at the end (Dec 11 expiry).

### Worst chains (bid/ask)

- Sold 2025-09-03 K350, ended 2025-09-19, 1 rolls, net -36984 (ITM-closed)
- Sold 2025-09-10 K365, ended 2025-09-19, 0 rolls, net -29657 (ITM-closed)
- Sold 2025-05-07 K290, ended 2025-05-16, 0 rolls, net -27507 (ITM-closed)
- Sold 2026-07-29 K320, ended 2026-08-21, 2 rolls, net -16520 (ITM-closed)
- Sold 2026-04-29 K390, ended 2026-05-22, 2 rolls, net -14996 (ITM-closed)
- Sold 2025-04-09 K237.5, ended 2025-05-09, 3 rolls, net -11202 (ITM-closed)

### What happened to the bad weeks

- 2025-05-07 K290: no roll possible -> ITM-closed, chain net -27507 vs baseline -27507 (2025-05-16)
- 2025-09-03 K350: 2025-09-12 rolled K350 -> K350 exp 2025-09-19 (credit +67 after fees, spot 395.94) -> ITM-closed, chain net -36984 vs baseline -21827 (2025-09-19)
- 2025-09-10 K365: no roll possible -> ITM-closed, chain net -29657 vs baseline -29657 (2025-09-19)
- 2026-04-08 K372.5: 2026-04-17 rolled K372.5 -> K375 exp 2026-04-24 (credit +267 after fees, spot 400.62); 2026-04-24 rolled K375 -> K395 exp 2026-05-01 (credit +98 after fees, spot 376.30) -> expired-after-roll, chain net +1798 vs baseline -12897 (2026-05-01)
- 2026-04-29 K390: 2026-05-08 rolled K390 -> K390 exp 2026-05-15 (credit +242 after fees, spot 428.35); 2026-05-15 rolled K390 -> K390 exp 2026-05-22 (credit +217 after fees, spot 422.24) -> ITM-closed, chain net -14996 vs baseline -15907 (2026-05-22)
- 2026-11-25 K380: 2026-12-04 rolled K380 -> K380 exp 2026-12-11 (credit +492 after fees, spot 410.65) -> open-mtm, chain net +4309 vs baseline -11682 (2026-12-11)
- 2025-03-19 K242.5: 2025-03-28 rolled K242.5 -> K245 exp 2025-04-04 (credit +668 after fees, spot 263.55) -> expired-after-roll, chain net +3515 vs baseline -8532 (2025-04-04)
- 2025-04-16 K260: 2025-04-25 rolled K260 -> K260 exp 2025-05-02 (credit +642 after fees, spot 284.95) -> ITM-closed, chain net -9214 vs baseline -8757 (2025-05-02)

## Cap: skipped Wednesdays (bid/ask)

- 21 Wednesdays skipped (all because a rolled position plus the previous week's call already made 10 open), 105 contracts. Premium given up: $67744 (net of fees). Those same 5-contract trades made **+18967** in the baseline, so skipping cost net P&L but also avoided some of the baseline losers (e.g. Apr 23 2025 -9,632, Dec 10 2025 -6,107, Aug 12 2026 -8,397).
- Dates: 2025-01-22, 2025-04-02, 2025-04-23, 2025-04-30, 2025-07-23, 2025-08-20, 2025-09-17, 2025-12-03, 2025-12-10, 2025-12-17, 2025-12-24, 2025-12-31, 2026-04-22, 2026-05-13, 2026-05-20, 2026-06-03, 2026-08-12, 2026-08-19, 2026-09-02, 2026-10-14, 2026-12-09

## Shares at risk (bid/ask)

- 26 of the 34 rolls left the short call still in the money (new strike below the Friday close). Deepest: 13.1% ITM (Sep 12 2025, K350 vs 395.94, 5 contracts, intrinsic exposure about $22970). Only one roll left the call more than 10% ITM. The 10-contract cap equals the 1,000 shares, so every open call is covered, but a rolled ITM call means assignment risk instead of a cash loss for another week.
- Open at the end (Dec 9 2026 close 349.02): K380 and K440, both OTM. The Dec 4 2026 roll of the Nov 25 call is +$4,309 vs -$11,682 in the baseline.
- Mid fills: 52 rolls left the call ITM; up to 32.1% ITM (exposure about $45780) and several chains stayed 10-30% ITM for weeks (Sep-Dec 2025 chain rolled 13 times and ended at -47255).

## Data gaps / caveats
- The 15:55 snapshot only holds the expiring weekly and the NEXT weekly (2 expirations); there is no 2-week-later expiry, so step 3 is never testable. Every roll is a 1-week roll; when no 1-week credit existed the position was closed (7 times).
- Strikes are limited to the cached range (about +/-20% of spot): the credit search is capped at the highest cached strike, and deep ITM old strikes can lack a 15:55 quote (intrinsic used, flagged in chains.csv notes; not needed in the bid/ask run).
- ITM is judged from the official close (same as the baseline), not from the 15:55 spot.
- A credit is a price difference only (bid(new) - ask(old)); for a deep ITM call at the same strike it is essentially the extra week of time value, i.e. the roll adds a week of exposure to further rallies. Results are very path dependent: with bid/ask fills no credit roll existed for the May 7 and Sep 10 2025 calls (closed exactly as in the baseline) and the Sep 3 2025 call rolled once into the Sep 19 spike and lost more; most of the gain comes from smaller ITM weeks (Mar 2025, Apr 2026, Nov 2026) where the stock fell back after the roll. With mid fills a credit is easy to find, chains of up to 13 rolls build up through a rally and the two-year total is below the baseline.
