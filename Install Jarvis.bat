@echo off
setlocal
cd /d "%~dp0"
title Install JARVIS 4.0
where python >nul 2>nul
if errorlevel 1 (
  where winget >nul 2>nul
  if errorlevel 1 (
    echo Python 3.11 or 3.12 is required. Opening python.org...
    start https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo Installing Python 3.12...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo Close this window, reopen it, and run Install Jarvis.bat again.
  pause
  exit /b 0
)

echo Installing JARVIS 4.0 voice, AI, tray, monitoring, wake-word and integration packages...
python -m pip install --upgrade pip
python -m pip install --upgrade -r requirements.txt
python -m pip install --upgrade pyaudio
if errorlevel 1 (
  echo PyAudio did not install automatically. Trying pipwin...
  python -m pip install pipwin
  python -m pipwin install pyaudio
)
if errorlevel 1 (
  echo.
  echo PyAudio could not be installed. The dashboard can still run, but voice input may not work.
)

echo.
echo Creating a desktop shortcut to the launcher...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\JARVIS 4.0 Setup.lnk'); $s.TargetPath='%~dp0Start Jarvis.bat'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0Jarvis.ico'; $s.Save()" >nul 2>nul

echo.
echo Dependencies installed. Run Build Jarvis EXE.bat to create Jarvis.exe.
echo Screen OCR also requires the separate Tesseract OCR Windows application.
pause
endlocal
