@echo off
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0BrickNet\src;%~dp0;%PYTHONPATH%"
set "PY=python"
if exist "%~dp0..\BrickNet\.venv\Scripts\python.exe" set "PY=%~dp0..\BrickNet\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if exist "%~dp0.bricknet-env\python.exe" (
    set "PY=%~dp0.bricknet-env\python.exe"
    set "PATH=%~dp0.bricknet-env\Library\bin;%PATH%"
)
if not defined BRICKNET_DATA (
    if exist "%~dp0.bricknet-data\cvx\*.cvx.obj" (
        set "BRICKNET_DATA=.bricknet-data"
    ) else if exist "%~dp0..\BrickNet\weights\cvx\*.cvx.obj" (
        set "BRICKNET_DATA=..\BrickNet\weights"
    )
)
if "%~1"=="" goto demo
"%PY%" -B -m decision %*
set "CODE=%ERRORLEVEL%"
goto end
:demo
echo Running the go-kart comparison. Results go to output\decision.
"%PY%" -B -m decision run tests\models\n10-12101-0.path --compare --prompt "A small blue go-kart with a steering wheel and four rubber tires."
set "CODE=%ERRORLEVEL%"
pause
:end
popd
exit /b %CODE%
