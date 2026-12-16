@echo off
title Enable JARVIS Auto-Start on Laptop Boot
color 0a
cd /d "%~dp0JARVIS\JARVIS"
.venv\Scripts\python.exe autostart.py --install
echo.
echo [SUCCESS] Every time your laptop turns ON, JARVIS Backend + Mobile HUD + "Hey Dude" voice wake will start automatically!
echo [TIP] To start it right now without rebooting, run Start_BACKGROUND_JARVIS.bat or Start_JARVIS.bat
pause
