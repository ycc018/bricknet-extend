@echo off
setlocal DisableDelayedExpansion
title BrickNet - Replay
pushd "%~dp0" || exit /b 1
call "%~dp0run-env.cmd" || exit /b 1
"%PY%" -B -u -m experiments.selected --open %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
popd
exit /b %CODE%
