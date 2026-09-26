@echo off
rem Double-click: score every journaled TradingView alert on real 1-minute bars
rem (trades, win %%, avg R, net $, drawdown). Needs DATABENTO_API_KEY; costs cents.
cd /d "%~dp0"
py score_journal.py %*
pause
