@echo off
setlocal
pushd "%~dp0" || exit /b 1
call "%~dp0run-env.cmd" || exit /b 1
if "%~1"=="" goto demo
"%PY%" -B -m verifier %*
set "CODE=%ERRORLEVEL%"
goto end
:demo
echo Verifying the sample in axis-review.
"%PY%" -B -m verifier axis-review\round-round.ldr -o output\verifier\round-round.json
set "CODE=%ERRORLEVEL%"
pause
:end
popd
exit /b %CODE%
