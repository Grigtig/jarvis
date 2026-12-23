@echo off
setlocal
cd /d "%~dp0"
title Install JARVIS 4.2.1
where python >nul 2>nul
if errorlevel 1 (
  where winget >nul 2>nul
  if errorlevel 1 (
    echo Python 3.12 is required. Opening python.org...
    start https://www.python.org/downloads/release/python-31210/
    pause
    exit /b 1
  )
  echo Installing Python 3.12...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo Close this window, reopen it, and run Install Jarvis.bat again.
  pause
  exit /b 0
)

echo Installing JARVIS 4.2.1 voice, AI, tray, monitoring, wake-word and integration packages...
python install_check.py --python
if errorlevel 1 goto failed
python -m pip install --upgrade pip
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto failed
python -m pip install --upgrade pyaudio
if errorlevel 1 goto failed
python install_check.py
if errorlevel 1 goto failed

echo.
echo Creating a desktop shortcut to the launcher...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\JARVIS 4.2.1 Setup.lnk'); $s.TargetPath='%~dp0Start Jarvis.bat'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0Jarvis.ico'; $s.Save()" >nul 2>nul

echo.
echo INSTALL COMPLETE. Next: run Check Voice.bat, then Start Jarvis.bat.
echo For AI answers, install Ollama for Windows from https://ollama.com/download/windows
echo then open "AI model" in the JARVIS sidebar and press Download.
echo Screen OCR also requires the separate Tesseract OCR Windows application.
pause
endlocal
exit /b 0

:failed
echo.
echo INSTALL DID NOT FINISH. The reason is in the lines above.
echo Take a screenshot of this window and send it for help.
pause
exit /b 1
