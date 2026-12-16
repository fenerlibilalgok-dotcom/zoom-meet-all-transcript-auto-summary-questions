@echo off
REM Builds CallNoteTaker.exe - double-click this file on Windows.
cd /d "%~dp0"
echo Installing build tools...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
  echo.
  echo Python or pip not found. Install Python 3.10+ from python.org and tick "Add Python to PATH".
  pause
  exit /b 1
)
echo Building the app...
python -m PyInstaller --noconfirm --onedir --windowed --name CallNoteTaker ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all soundcard ^
  --hidden-import call_notes --hidden-import send_notes call_notes_gui.py
if errorlevel 1 (
  echo Build failed - see messages above.
  pause
  exit /b 1
)
echo.
echo Done! Your app is in:  dist\CallNoteTaker\CallNoteTaker.exe
echo Copy the whole dist\CallNoteTaker folder anywhere; make a desktop shortcut to the .exe.
start "" "dist\CallNoteTaker"
pause
