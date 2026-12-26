@echo off
setlocal
pushd "%~dp0" || exit /b 1
call "%~dp0run-env.cmd" || exit /b 1
if "%~1"=="" goto demo
"%PY%" -B -m pipeline %*
set "CODE=%ERRORLEVEL%"
goto end
:demo
echo Running the go-kart repair and full verification. Results go to output\pipeline.
"%PY%" -B -m pipeline run tests\models\n10-12101-0.path --mechanical --paint --compare --prompt "A small blue go-kart with a steering wheel and four rubber tires."
set "CODE=%ERRORLEVEL%"
pause
:end
popd
exit /b %CODE%
