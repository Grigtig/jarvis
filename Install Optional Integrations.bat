@echo off
cd /d "%~dp0"
title JARVIS Optional Integrations
python -m pip install --upgrade pytesseract winotify paho-mqtt obsws-python
if errorlevel 1 echo Some optional Python integrations could not be installed. Core JARVIS will still work.
echo.
echo For OCR, install the separate Tesseract OCR Windows application.
echo For highlights, enable OBS WebSocket and OBS replay buffer.
echo For smart home, configure %%APPDATA%%\JARVIS\integrations.json using integrations.example.json.
pause
