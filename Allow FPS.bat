@echo off
setlocal
cd /d "%~dp0"
title JARVIS: allow FPS readings
echo Windows only lets some accounts measure a game's frame rate.
echo This adds your account to the Windows group "Performance Log Users", and nothing else.
echo Windows will ask for permission. Restart your PC afterwards.
echo.
pause
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%~dp0tools\allow_fps.ps1\" \"%USERDOMAIN%\%USERNAME%\"'"
if errorlevel 1 (
  echo Nothing was changed, because the permission was not given.
  pause
)
endlocal
