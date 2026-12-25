@echo off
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
python -c "import webview" 2>nul || (
  echo First run: installing pywebview for the app window...
  python -m pip install --user pywebview
)
python -c "import cryptography.x509.verification, certifi" 2>nul || (
  echo Installing the part that checks Alexa requests really come from Amazon...
  python -m pip install --user --upgrade cryptography certifi
)
start "" pythonw movie_guide.py --replace
