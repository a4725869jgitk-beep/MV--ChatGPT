@echo off
setlocal
"%~dp0runtime\python.exe" "%~dp0app\launch.py" --cli %*
exit /b %ERRORLEVEL%
