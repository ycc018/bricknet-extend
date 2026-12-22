@echo off
rem Called from the project root by run-pipeline, run-decision and run-verifier.
set "PYTHONUTF8=1"
set "MKL_THREADING_LAYER=SEQUENTIAL"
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
exit /b 0
