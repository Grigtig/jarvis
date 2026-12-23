@echo off
cd /d "%~dp0"
title JARVIS voice check
if exist "Jarvis.exe" (
  start "" /wait "Jarvis.exe" --voice-check
) else (
  python jarvis_gui.py --voice-check >nul
)
type "%APPDATA%\JARVIS\voice_check.txt"
echo.
pause
