@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
"%~dp0.bricknet-render-env\Scripts\python.exe" -B -m renderer %*
exit /b %errorlevel%
