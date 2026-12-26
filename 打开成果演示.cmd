@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if exist "output\overview\index.html" (
    start "" "%~dp0output\overview\index.html"
    popd
    exit /b 0
)
if exist "output\collection\index.html" (
    start "" "%~dp0output\collection\index.html"
    popd
    exit /b 0
)
if exist "output\showcase\index.html" goto view
echo No showcase found. Building a local mechanical demo without GPU inference...
call "%~dp0run-env.cmd" || exit /b 1
"%PY%" -B -u -m experiments.showcase --out output\showcase --no-visual
if not exist "output\showcase\index.html" (
    echo Demo not ready. Check the environment with run-pipeline.cmd doctor.
    pause
    popd
    exit /b 2
)
:view
start "" "%~dp0output\showcase\index.html"
popd
exit /b 0
