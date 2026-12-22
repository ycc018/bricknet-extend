@echo off
setlocal
set "PATH=%~dp0.bricknet-env\Library\bin;%PATH%"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
set "BRICKNET_DATA=%~dp0.bricknet-data"
set "PYTHONUTF8=1"
rem Keep conda MKL and PyTorch from loading competing OpenMP runtimes.
set "MKL_THREADING_LAYER=SEQUENTIAL"
if "%~1"=="" (
    "%~dp0.bricknet-env\python.exe" -B -m verifier "%~dp0axis-review\round-round.ldr" -o "%~dp0output\verifier\round-round.json"
    if errorlevel 1 exit /b 1
    pause
) else (
    "%~dp0.bricknet-env\python.exe" -B -m verifier %*
)
