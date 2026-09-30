@echo off
rem Beat-the-Market momentum on US100.cash -- PAPER ONLY: journals decisions, never sends orders.
rem Runs next to the L2 bot (start_bot_ftmo.bat). Journal: calibration\mt5_btm_journal.csv
rem MT5 must be open and logged in. Restarts itself if it stops. Close this window to stop it.
cd /d "%~dp0"
:loop
py -u run_mt5_btm.py %*
echo %date% %time%  BTM paper stopped - restarting in 15 seconds (close this window to quit)
timeout /t 15 /nobreak >nul
goto loop
