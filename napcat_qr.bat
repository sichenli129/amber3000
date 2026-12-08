@echo off
chcp 65001 >nul
cd /d "%~dp0"

set NAPCAT_DIR=C:\CSstuff\NapCat.Shell.Windows.OneKey\NapCat.44498.Shell
set IVY_QQ=1461304492
set QRCODE=%NAPCAT_DIR%\versions\9.9.26-44498\resources\app\napcat\cache\qrcode.png

echo.
echo  ==========================================
echo    NapCat QR refresh (Ivy QQ %IVY_QQ%)
echo  ==========================================
echo.

if not exist "%NAPCAT_DIR%\NapCatWinBootMain.exe" (
  echo  [!!] NapCat not found at %NAPCAT_DIR%
  pause
  exit /b 1
)

echo  [>>] Starting NapCat in a visible window...
echo        Scan with the phone logged into Ivy QQ %IVY_QQ%.
echo        QR expires in ~2 min — run this script again if it does.
echo.
start "NapCat-Ivy" cmd /k call "%~dp0napcat_ivy.bat"

echo  [..] Waiting for fresh qrcode.png ...
set /a WAIT=0
:WAIT_QR
timeout /t 2 /nobreak >nul
set /a WAIT+=2
if exist "%QRCODE%" goto OPEN_QR
if %WAIT% lss 30 goto WAIT_QR
echo  [!!] qrcode.png not found yet. Check the NapCat-Ivy window for the QR / URL.
goto DONE

:OPEN_QR
echo  [OK] Opening qrcode.png
start "" "%QRCODE%"

:DONE
echo.
echo  After scan succeeds:
echo    - Keep the NapCat-Ivy window open
echo    - amber3000 [QQ] WS errors should stop if run.bat is running
echo    - WebUI after login: http://localhost:6099
echo.
pause
