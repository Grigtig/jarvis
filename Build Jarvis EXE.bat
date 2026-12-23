@echo off
setlocal
cd /d "%~dp0"
title Build JARVIS

echo ======================================================
echo              BUILDING JARVIS EXE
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

python -m PyInstaller --noconfirm --clean Jarvis.spec
if errorlevel 1 (
  echo.
  echo BUILD FAILED. Copy the full error and send it for troubleshooting.
  pause
  exit /b 1
)
python installer\notices.py dist\JARVIS\THIRD_PARTY.txt
echo.
echo Jarvis.exe is ready: %~dp0dist\JARVIS\Jarvis.exe
echo Keep that whole folder together.

set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
  "%ISCC%" /Qp installer\setup.iss
  if not errorlevel 1 echo The installer is in the same dist folder.
) else (
  echo To make the installer as well, install Inno Setup 6 from https://jrsoftware.org/isdl.php and run this again.
)
pause
endlocal
