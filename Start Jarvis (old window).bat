@echo off
cd /d "%~dp0"
if exist "Jarvis.exe" (
  start "" "Jarvis.exe" --classic
  exit /b 0
)
where python >nul 2>nul
if errorlevel 1 (
  echo Python is required. Run Install Jarvis.bat first.
  pause
  exit /b 1
)
python jarvis_gui.py --classic
