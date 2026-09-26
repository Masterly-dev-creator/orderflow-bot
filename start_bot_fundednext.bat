@echo off
rem Double-click: TradingView webhook bot -> FundedNext $15k trial via the logged-in MT5 terminal
rem (REAL orders on that account). New York session only, $100 risk per trade (0.67%%: L2's worst past drawdown, 9.6R = $960, fits under the $1,200 guard stop),
rem guard at 5%% daily / 10%% total (confirm these on the FundedNext dashboard).
rem MT5 must be open, logged in, with Algo Trading ON. No password is used here.
rem MNQ -> FundedNext's Nasdaq CFD NDX100 ($10/point per lot, 0.01-lot steps; checked with mt5_check.py).
set MNQ_SYMBOL=NDX100
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_bot.ps1" -Execute mt5 -AccountSize 15000 -RiskUsd 100 -DailyLossPct 5 -TotalLossPct 10 -Sessions ny_rth -Mt5Symbols "MNQ=%MNQ_SYMBOL%" %*
pause
