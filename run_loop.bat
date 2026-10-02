@echo off
rem Runs one bot command forever (restarts 15 s after it stops). Used by start_*_mode.bat.
cd /d "%~dp0"
:loop
py -u %*
echo %date% %time%  stopped - restarting in 15 seconds (close this window to quit)
timeout /t 15 /nobreak >nul
goto loop
