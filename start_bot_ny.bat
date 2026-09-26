@echo off
rem Double-click: start the TradingView webhook bot in dry run, New York session only
rem (accepts alerts 08:30-15:00 CT, the window L2 was tested on).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_bot.ps1" -Sessions ny_rth %*
pause
