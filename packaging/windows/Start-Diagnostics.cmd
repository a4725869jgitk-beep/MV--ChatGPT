@echo off
setlocal
chcp 65001 >nul
echo WhiteDragon MV Studio startup diagnostics
echo Starting the Studio window with the simplified appearance.
echo The latest startup log is in %%LOCALAPPDATA%%\WhiteDragonMVStudio\logs.
"%~dp0runtime\python.exe" "%~dp0app\launch.py" --safe-startup
set "WD_STARTUP_RESULT=%ERRORLEVEL%"
if "%WD_STARTUP_RESULT%"=="0" exit /b 0
echo.
echo Studio exited with code %WD_STARTUP_RESULT%.
if defined LOCALAPPDATA if exist "%LOCALAPPDATA%\WhiteDragonMVStudio\logs\startup-safe.log" (
    echo Startup log in Local AppData
    type "%LOCALAPPDATA%\WhiteDragonMVStudio\logs\startup-safe.log"
)
if defined TEMP if exist "%TEMP%\WhiteDragonMVStudio\logs\startup-safe.log" (
    echo Startup log in Temp
    type "%TEMP%\WhiteDragonMVStudio\logs\startup-safe.log"
)
echo.
pause
exit /b %WD_STARTUP_RESULT%
