# Wednesday-to-Wednesday roll, 8 contracts (wed_roll8.py)

Rule (John): every Wednesday at 10:00 ET sell 8 TSLA calls (1,000 shares, 8 of 10 lots covered) at the bid, strike = first
listed strike >= 104% of spot, expiry = Friday of the following week (~9 days out). The next Wednesday at 10:00 ET buy
that batch back at the ask (ITM or OTM) and sell the new batch. One batch open at a time. Cash income only; no
reinvestment. Wednesday holiday -> next trading day (Dec 26 2024, Jan 2 2025). Last batch (sold Dec 9 2026, expiry Dec 18)
marked at the Dec 9 2026 15:55 ask.

Data: existing Databento OPRA cbbo-1m 10:00 ET cache (reports/y2025/quotes_merged.csv), Yahoo hourly spots. No new data bought.
Fees: strategy_backtest.sell_net / buy_cost. Batches are grouped by SALE month. Drawdown is on cumulative P&L by buyback date.

Files: wed_roll8_trades.csv (fill_type bid = primary bid/ask, mid = sensitivity), monthly_pl.csv, monthly_pl_mid.csv, summary.json.

| Period (by sale date) | Weeks | Net P&L bid/ask | Net P&L mid | Win / lose weeks | Avg premium/wk | Avg buyback/wk | Max DD (bid/ask) |
|---|---|---|---|---|---|---|---|
| 2024_stub | 3 | -9451 | -9111 | 2 / 1 | 8234 | 11385 | 27051 |
| 2025 | 53 | +9432 | +15752 | 38 / 15 | 6088 | 5910 | 70785 |
| 2026 | 49 | +11856 | +18084 | 35 / 14 | 4154 | 3912 | 27110 |
| 2025_2026 | 102 | +21288 | +33836 | 73 / 29 | 5159 | 4950 | 70785 |
| all | 105 | +11837 | +24725 | 75 / 30 | 5247 | 5134 | 70785 |

Worst 5 weeks (sale day, bid/ask): 2025-09-10 -38651 (K365); 2025-05-07 -36611 (K290); 2024-12-11 -27051 (K430); 2026-11-25 -25891 (K380); 2025-03-19 -24931 (K242.5)

Data notes:
- Sale Wed Jul 22 2026 (K392.5, exp Jul 31): the Jul 29 buyback strike was outside the cache (spot fell to ~305, strike >20% OTM,
  no quote any snapshot). Bought back at intrinsic = $0, cost $0 (real cost would be ~1 cent/contract; immaterial).
- 5 batches expire on a Thursday (Friday holiday); 7 batches have 8 days to expiry for the same reason.
- The Dec 2024 stub (3 batches, Dec 11/18/26) is shown separately; year totals above are 2025 and 2026 sale dates only.
- Last batch is open mark-to-market at the 15:55 ask (mid in the mid run).
