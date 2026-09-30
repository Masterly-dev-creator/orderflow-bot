@echo off
rem Beat-the-Market momentum LIVE on the FTMO account MT5 is logged into (REAL orders on that account).
rem 0.4 lot US100.cash, magic 770078 (L2 uses 770077), emergency stop 1.5%%, flat at the close.
rem Decisions every 30 min from 09:00 CT; momentum part only (the gap trade stays paper).
rem Runs next to the L2 bot (start_bot_ftmo.bat). Journal: calibration\mt5_btm_journal.csv
rem MT5 must be open, logged in, Algo Trading ON. Restarts itself if it stops. Close this window to stop it.
cd /d "%~dp0"
:loop
py -u run_mt5_btm.py --execute mt5 --lots 0.4 --magic 770078 --stop-pct 1.5 --account-size 25000 %*
echo %date% %time%  BTM live stopped - restarting in 15 seconds (close this window to quit)
timeout /t 15 /nobreak >nul
goto loop
