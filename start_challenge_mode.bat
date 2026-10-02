@echo off
rem CHALLENGE MODE: L2 + BTM on the FTMO account MT5 is logged into, sized by orderflow/sizing.py
rem   challenge = L2 $700 risk + BTM 2.4 lot per $25k, drawdown-scaled (pass faster)
rem   funded    = L2 $500 risk + BTM 1.6 lot per $25k, drawdown-scaled (keep the account alive)
rem Set ACCOUNT to the account size. Opens one window per bot. Close both windows to stop.
rem Do NOT run this next to start_bot_ftmo.bat / start_btm_live.bat (they are the trial set-up).
set ACCOUNT=25000
set MT5_PATH=C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe
cd /d "%~dp0"
start "L2 challenge" cmd /c "for /l %%i in () do (py -u run_mt5_l2.py --execute mt5 --mode challenge --account-size %ACCOUNT% --daily-loss-pct 5 --total-loss-pct 10 --mt5-path ""%MT5_PATH%"" --symbol US100.cash & timeout /t 15 /nobreak >nul)"
start "BTM challenge" cmd /c "for /l %%i in () do (py -u run_mt5_btm.py --execute mt5 --mode challenge --account-size %ACCOUNT% --magic 770078 --stop-pct 1.5 & timeout /t 15 /nobreak >nul)"
