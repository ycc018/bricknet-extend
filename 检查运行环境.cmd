@echo off
setlocal DisableDelayedExpansion
call "%~dp0run-pipeline.cmd" doctor
set "CODE=%ERRORLEVEL%"
pause
exit /b %CODE%
