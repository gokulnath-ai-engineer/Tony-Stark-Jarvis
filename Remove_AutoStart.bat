@echo off
title Disable JARVIS Auto-Start
color 0e
cd /d "%~dp0JARVIS\JARVIS"
.venv\Scripts\python.exe autostart.py --remove
pause
