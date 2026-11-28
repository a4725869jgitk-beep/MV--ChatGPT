@echo off
setlocal EnableExtensions DisableDelayedExpansion
if not exist "%~dp0runtime\python.exe" goto missing_files
if not exist "%~dp0app\launch.py" goto missing_files

echo Opening WhiteDragon MV Studio...
"%~dp0runtime\python.exe" "%~dp0app\launch.py"
set "WD_STUDIO_RESULT=%ERRORLEVEL%"
if "%WD_STUDIO_RESULT%"=="0" exit /b 0

echo.
echo Studio exited with code %WD_STUDIO_RESULT%.
if defined LOCALAPPDATA echo Startup log "%LOCALAPPDATA%\WhiteDragonMVStudio\logs\startup.log"
if defined TEMP echo Temporary startup log "%TEMP%\WhiteDragonMVStudio\logs\startup.log"
pause
exit /b %WD_STUDIO_RESULT%

:missing_files
echo Studio files are missing. Place Start-Studio.cmd next to the app and runtime folders.
pause
exit /b 2
