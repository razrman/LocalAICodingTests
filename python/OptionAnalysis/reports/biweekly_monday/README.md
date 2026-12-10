# Every other Monday, 10 contracts (biweekly 104% calls)

Script: `backtest/biweekly_monday.py` (run from the project root with `.venv/bin/python backtest/biweekly_monday.py`).

Rules: every second Monday at 10:00 ET sell 10 TSLA calls on 1,000 shares, strike = first listed strike >= 104% of spot
(quote-quality filter as in the other 10:00 scripts), for the Friday after next (2nd weekly expiration). Hold to expiry.
No overlap: the next sale is the Monday after the previous expiry. Monday closed -> Tuesday 10:00. Expiry Friday closed ->
listed Thursday expiry. ITM at expiry -> bought back at the expiry-day 15:55 ask; open calls at the end marked at the
Dec 9 2026 15:55 ask. Same commissions/fees as the other scripts.

Phases: A = sales in the weeks of Dec 9 2024 (sold Tue Dec 10, data starts Dec 10), Dec 23, ...; B = sales in the weeks of
Dec 16 2024, Dec 30, ...

Spot gaps: Yahoo hourly has no bar on Dec 10 2024, Feb 2 2026, Jul 13 2026; put-call parity from the 10:00 option quotes is used.

Files: `biweekly_monday_trades.csv` (every cycle, both phases, bid and mid), `biweekly_monday_summary.json`,
`monthly_account.csv` (month-end account view), `run.txt`.

Option-only net (by expiry year), bid / mid:
- Phase A: 2025 $53,375 / $55,375; 2026 $85,633 / $88,333
- Phase B: 2025 $47,424 / $50,099; 2026 $61,164 / $63,314

Account (1,000 shares + option cash aside), start $403,840 (Dec 31 2024 close), today TSLA $347.87:
Phase A bid $486,878; Phase B bid $456,458; buy-and-hold $347,870.
