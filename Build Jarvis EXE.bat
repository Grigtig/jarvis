@echo off
setlocal
cd /d "%~dp0"
title Build JARVIS 6.0

echo ======================================================
echo              BUILDING JARVIS 6.0 EXE
echo ======================================================
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.11 or 3.12 is required. Run Install Jarvis.bat first.
  pause
  exit /b 1
)

python install_check.py --python
if errorlevel 1 (
  pause
  exit /b 1
)
echo Installing / updating build dependencies...
python -m pip install --upgrade pip
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
  echo Dependency installation failed. Check the error above.
  pause
  exit /b 1
)

python -m pip install --upgrade pyaudio
if errorlevel 1 (
  echo PyAudio is unavailable. Voice input may not work in this build.
  echo The dashboard and text commands will still build.
)
set PAUDIO_HIDDEN=
python -c "import pyaudio" >nul 2>nul && set PAUDIO_HIDDEN=--hidden-import pyaudio

echo.
echo Cleaning previous build files...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

if not exist "%~dp0ui\index.html" (
  echo The ui folder is missing. Extract the whole ZIP again, then rerun this file.
  pause
  exit /b 1
)
if not exist "%~dp0models\hey_jarvis_v0.1.onnx" (
  echo The models folder is missing. Extract the whole ZIP again, then rerun this file.
  pause
  exit /b 1
)

echo.
echo Checking application icon...
set "ICON_ARGS="
if exist "%~dp0Jarvis.ico" (
  set ICON_ARGS=--icon "%~dp0Jarvis.ico"
  echo Icon found: %~dp0Jarvis.ico
) else (
  echo WARNING: Jarvis.ico was not found. Building with the default Windows icon.
  echo You can add Jarvis.ico beside this batch file and rebuild for the custom icon.
)

echo.
echo Compiling JARVIS.exe. This may take several minutes...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name Jarvis --specpath build %ICON_ARGS% ^
  --add-data "%~dp0models;models" ^
  --add-data "%~dp0ui;ui" ^
  --add-data "%~dp0tools;tools" ^
  --collect-all webview ^
  --collect-all pythonnet ^
  --collect-all clr_loader ^
  --collect-all speech_recognition ^
  --collect-all edge_tts ^
  --collect-all pygame ^
  --collect-all pystray ^
  --collect-all sounddevice ^
  --collect-all openwakeword ^
  --collect-all onnxruntime ^
  --collect-all psutil ^
  --collect-all pytesseract ^
  --collect-all winotify ^
  --collect-all paho ^
  --collect-all obsws_python ^
  --collect-data certifi ^
  --hidden-import keyboard ^
  %PAUDIO_HIDDEN% ^
  --hidden-import jarvis4_core ^
  --hidden-import jarvis_ai ^
  --hidden-import clr ^
  --hidden-import winreg ^
  jarvis_gui.py
if errorlevel 1 (
  echo.
  echo BUILD FAILED. Copy the full error and send it for troubleshooting.
  pause
  exit /b 1
)

copy /y "dist\Jarvis.exe" "Jarvis.exe" >nul
if errorlevel 1 (
  echo Could not copy the executable.
  pause
  exit /b 1
)

echo.
echo Creating desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\JARVIS 6.0.lnk'); $s.TargetPath='%~dp0Jarvis.exe'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0Jarvis.exe'; $s.Save()" >nul 2>nul

echo.
echo BUILD COMPLETE!
echo Your executable is: %~dp0Jarvis.exe
echo Keep this folder in the same location after enabling Windows startup.
echo For screen OCR, also install the Tesseract OCR Windows application.
echo For OBS highlights, enable OBS WebSocket and replay buffer.
pause
endlocal
