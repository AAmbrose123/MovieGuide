@echo off
rem Builds MovieGuide.exe on this PC (for testing - releases are built by GitHub).
cd /d "%~dp0"
python -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo.
  echo Python is not installed on this PC ^(or only the Microsoft Store shortcut is there^).
  echo Install Python 3 from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
  echo then run this again.
  echo.
  pause
  exit /b 1
)
python -m pip install --user --upgrade pyinstaller pywebview certifi cryptography
python -m PyInstaller --noconfirm --onefile --windowed --name MovieGuide --icon MovieGuide.ico --add-data "guide_ui.html;." --add-data "remote_ui.html;." --add-data "android/assets/connect.html;." --add-data "looks;looks" --add-data "MovieGuide.ico;." --collect-all webview --collect-data certifi --hidden-import certifi --hidden-import cryptography.x509.verification movie_guide.py
echo.
echo Built: %~dp0dist\MovieGuide.exe
pause
