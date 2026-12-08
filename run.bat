@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo  ==========================================
echo    amber3000 - Ivy - NULL/SECTOR
echo  ==========================================
echo.

set PYTHON=C:\CSstuff\Minicoda3\python.exe
set CLOUDFLARED=C:\CSstuff\cloudflared.exe
set TUNNEL_LOG=%TEMP%\amber_tunnel.log
set NAPCAT_DIR=C:\CSstuff\NapCat.Shell.Windows.OneKey\NapCat.44498.Shell
set IVY_QQ=1461304492

echo  [OK] Python found (conda base).
echo.

if exist "%NAPCAT_DIR%\NapCatWinBootMain.exe" goto START_NAPCAT
echo  [!!] NapCat not found at %NAPCAT_DIR% — QQ bridge will not start.
goto AFTER_NAPCAT

:START_NAPCAT
echo  [^>^>] Starting NapCat (Ivy QQ %IVY_QQ%)...
echo        If login is needed, a NapCat window + qrcode.png will open.
start "NapCat-Ivy" cmd /k call "%~dp0napcat_ivy.bat"
timeout /t 8 /nobreak >nul
set QRCODE=%NAPCAT_DIR%\versions\9.9.26-44498\resources\app\napcat\cache\qrcode.png
if exist "%QRCODE%" (
  start "" "%QRCODE%"
  echo  [OK] Opened qrcode.png - scan with Ivy QQ on your phone.
) else (
  echo  [OK] NapCat launched. Check the NapCat-Ivy window if login is needed.
)
echo.

:AFTER_NAPCAT

if not exist "%CLOUDFLARED%" goto START_APP

echo  [^>^>] Starting Cloudflare tunnel...
if exist "%TUNNEL_LOG%" del "%TUNNEL_LOG%"
start /b "" "%CLOUDFLARED%" tunnel --url http://localhost:5000 > "%TUNNEL_LOG%" 2>&1

set /a WAIT=0
:WAIT_LOOP
timeout /t 1 /nobreak >nul
set /a WAIT+=1
findstr /i "https://.*trycloudflare.com" "%TUNNEL_LOG%" >nul 2>&1
if %errorlevel%==0 goto URL_FOUND
if %WAIT% lss 15 goto WAIT_LOOP
echo  [!!] Tunnel URL not found, continuing anyway.
goto START_APP

:URL_FOUND
for /f "usebackq tokens=*" %%A in (`powershell -NoProfile -Command "(Get-Content '%TUNNEL_LOG%' | Select-String 'https://[a-z0-9-]+\.trycloudflare\.com').Matches[0].Value"`) do set TUNNEL_URL=%%A
echo.
echo  ============================================
echo    /CALL URL: %TUNNEL_URL%/call
echo  ============================================
echo.
echo %TUNNEL_URL%/call| clip
echo  [OK] URL copied to clipboard!
echo.

:START_APP
echo  [LLM] deepseek (deepseek-v4-pro) ^| IVY_CHAT_MODEL=deepseek-v4-pro
echo  [^>^>] Starting amber3000...
echo.
start "" "http://localhost:5000"
%PYTHON% webui_public/app.py

pause
