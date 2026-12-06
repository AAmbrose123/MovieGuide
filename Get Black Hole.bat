@echo off
cd /d "%~dp0"
echo Downloading NASA's black hole visualization (public domain, NASA Goddard / Jeremy Schnittman)...
if not exist looks-src mkdir looks-src
curl.exe -L --fail --retry 3 -A "MovieGuide/1.0" -o "looks-src\nasa-blackhole-edgeon.mp4" "https://svs.gsfc.nasa.gov/vis/a010000/a013300/a013326/BH_AccretionDisk_Sim_Stationary_1080.mp4" > "looks-src\bh-log.txt" 2>&1
if errorlevel 1 (
  echo curl failed, trying PowerShell...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try { Invoke-WebRequest -Uri 'https://svs.gsfc.nasa.gov/vis/a010000/a013300/a013326/BH_AccretionDisk_Sim_Stationary_1080.mp4' -OutFile 'looks-src\nasa-blackhole-edgeon.mp4' -UseBasicParsing -UserAgent 'MovieGuide/1.0' } catch { $_ | Out-String | Add-Content 'looks-src\bh-log.txt'; exit 1 }"
)
if exist "looks-src\nasa-blackhole-edgeon.mp4" (
  echo done> "looks-src\bh-done.txt"
  echo.
  echo Done! You can close this window.
) else (
  echo.
  echo The download didn't work - see looks-src\bh-log.txt
)
timeout /t 8 >nul
