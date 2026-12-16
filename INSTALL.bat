@echo off
REM Call Note-Taker installer - double-click me.
cd /d "%~dp0"
title Call Note-Taker setup
where python >nul 2>nul
if errorlevel 1 (
  echo Python not found - installing it now...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo.
    echo Could not install Python automatically.
    echo Install it from https://www.python.org/downloads/ and TICK "Add Python to PATH", then run this again.
    pause & exit /b 1
  )
  echo Python installed. Close this window and double-click INSTALL.bat again.
  pause & exit /b 0
)
echo Installing parts (a few minutes the first time)...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 ( echo Install failed - see above. & pause & exit /b 1 )
echo.
echo Setting up the free AI (Ollama)...
where ollama >nul 2>nul
if errorlevel 1 if not exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
  echo Installing Ollama - a few minutes...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://ollama.com/install.ps1 | iex"
)
set "OLL=ollama"
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLL=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
start "" /b "%OLL%" serve >nul 2>nul
timeout /t 5 >nul
echo Downloading the AI model (about 2 GB, skipped if already downloaded)...
"%OLL%" pull llama3.2
if errorlevel 1 (
  echo.
  echo Could not set up the free AI. The app still works with basic summaries.
  echo You can install Ollama later from https://ollama.com/download and run INSTALL.bat again.
)
echo.
echo Creating desktop shortcut...
for /f "delims=" %%P in ('python -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set PYW=%%P
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Call Note-Taker.lnk');$s.TargetPath='%PYW%';$s.Arguments='\"%~dp0call_notes_gui.py\"';$s.WorkingDirectory='%~dp0';$s.Save()"
echo.
echo Done! Opening Call Note-Taker. Next time use the "Call Note-Taker" icon on your desktop.
start "" "%PYW%" "%~dp0call_notes_gui.py"
timeout /t 5 >nul
