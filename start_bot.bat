@echo off
rem Double-click to start the TradingView webhook bot (dry run by default).
rem Pass options through, e.g.:  start_bot.bat -Execute ftmo -AccountSize 100000
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_bot.ps1" %*
pause
