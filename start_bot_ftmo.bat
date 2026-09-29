@echo off
rem Double-click (also runs at Windows login): L2 straight from MT5 on the FTMO $25k trial.
rem No TradingView, no webhook, no tunnel. REAL orders on the account the FTMO terminal is logged into.
rem $175 risk per trade, FTMO 5%% daily / 10%% total guard, New York session (signals 09:00-14:30 CT, flat 14:55).
rem MT5 must be open, logged in, Algo Trading ON. No password here. Journal: calibration\mt5_l2_journal.csv
rem Restarts itself if it stops. Close this window to stop the bot.
set MT5_PATH=C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe
set SYMBOL=US100.cash
cd /d "%~dp0"
if not exist "%MT5_PATH%" (
  echo FTMO MetaTrader 5 not found at "%MT5_PATH%" - install it or fix MT5_PATH in this file.
  pause
  exit /b 1
)
:loop
py -u run_mt5_l2.py --execute mt5 --account-size 25000 --risk-usd 175 --daily-loss-pct 5 --total-loss-pct 10 --mt5-path "%MT5_PATH%" --symbol %SYMBOL% %*
echo %date% %time%  bot stopped - restarting in 15 seconds (close this window to quit)
timeout /t 15 /nobreak >nul
goto loop
