@echo off
setlocal DisableDelayedExpansion
title BrickNet
pushd "%~dp0" || exit /b 1
call "%~dp0run-env.cmd" || exit /b 1
"%PY%" -B -u -m pipeline.launcher
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
popd
exit /b %CODE%
