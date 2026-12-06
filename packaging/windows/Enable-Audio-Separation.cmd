@echo off
setlocal
"%~dp0runtime\python.exe" "%~dp0app\install_stems.py" %*
set "WD_RESULT=%ERRORLEVEL%"
if not "%WD_RESULT%"=="0" pause
exit /b %WD_RESULT%
