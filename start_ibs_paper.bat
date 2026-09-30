@echo off
rem IBS Nasdaq mean reversion on US100.cash -- PAPER ONLY: journals entries/exits, never sends orders.
rem Checks every weekday at 15:57 CT. Journal: calibration\mt5_ibs_journal.csv
rem MT5 must be open and logged in. Restarts itself if it stops. Close this window to stop it.
cd /d "%~dp0"
:loop
py -u run_mt5_ibs.py %*
echo %date% %time%  IBS paper stopped - restarting in 15 seconds (close this window to quit)
timeout /t 15 /nobreak >nul
goto loop
