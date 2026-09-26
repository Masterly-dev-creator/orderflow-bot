@echo off
rem Double-click: TradingView webhook bot -> FTMO $25k trial via the FTMO MT5 terminal
rem (REAL orders on whatever account that terminal is logged into). New York session only,
rem $175 risk per trade (L2's worst past drawdown, 9.6R = $1,680, fits under the $2,000 guard stop),
rem guard at FTMO's 5%% daily / 10%% total. MT5 must be open, logged in, Algo Trading ON. No password here.
rem MT5_PATH picks FTMO's terminal (other MT5s are installed too); MNQ -> US100.cash ($1/point per lot, 0.01-lot steps; checked with mt5_check.py).
set MT5_PATH=C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe
set MNQ_SYMBOL=US100.cash
cd /d "%~dp0"
if not exist "%MT5_PATH%" (
  echo FTMO MetaTrader 5 not found at "%MT5_PATH%" - install it from the FTMO client area, or fix MT5_PATH in this file.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_bot.ps1" -Execute mt5 -AccountSize 25000 -RiskUsd 175 -DailyLossPct 5 -TotalLossPct 10 -Sessions ny_rth -Mt5Path "%MT5_PATH%" -Mt5Symbols "MNQ=%MNQ_SYMBOL%" %*
pause
