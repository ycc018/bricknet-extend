@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "py=%~dp0.bricknet-env\python.exe"
set "renderpy=%~dp0.bricknet-render-env\Scripts\python.exe"
set "PATH=%~dp0.bricknet-env\Library\bin;%PATH%"
set "BRICKNET_DATA=%~dp0.bricknet-data"
set "models=%BRICKNET_DATA%\models"
set "PYTHONUTF8=1"
set "HF_HUB_OFFLINE=1"

set "out=%~dp0output\bricknet\run-%RANDOM%-%RANDOM%"
mkdir "%out%" || goto failed
echo Describe your model in English, or press Enter for a small red car.
"%py%" -c "import json; print(json.dumps({'caption': input().strip() or 'A small red car with four black wheels.'}))" > "%out%\prompt.jsonl" || goto failed

set "attempt=1"
:generate
echo Generating sample %attempt% of up to 3...
"%py%" BrickNet\scripts\generate.py ^
  --model "%models%\Qwen3-0.6B" ^
  --lora "%models%\BrickNet-0.6B-PT" ^
  --lora "%models%\BrickNet-0.6B-SFT" ^
  --batch_size 1 --prompts_file "%out%\prompt.jsonl" ^
  --output "%out%\generated.jsonl" || goto failed
"%py%" -m bricknet score "%out%\generated.jsonl" "%out%\scored.jsonl" || goto failed
"%py%" -m bricknet path2ldr "%out%\generated.jsonl" -o "%out%" || goto failed
if exist "%out%\0.ldr" goto render
if %attempt% GEQ 3 (
    echo No sample could be converted to LDraw. Try a shorter English description.
    goto failed
)
echo This sample could not be parsed. Keeping its files and trying again.
ren "%out%\generated.jsonl" "generated-%attempt%.jsonl" || goto failed
ren "%out%\scored.jsonl" "scored-%attempt%.jsonl" || goto failed
set /a "attempt+=1"
goto generate

:render
echo Model saved to "%out%\0.ldr"
echo Rendering PNG with BrickNet-Render...
"%renderpy%" -m bricknet_render "%out%\0.ldr" "%out%" --resolution 768x768 --samples 48 --yaw0 35 --pitch -24 || goto failed
if not exist "%out%\0.png" (
    echo Rendering ended without a PNG.
    goto failed
)
echo Image saved to "%out%\0.png"
popd
pause
exit /b 0

:failed
echo Check the message above. Output folder: "%out%"
popd
pause
exit /b 1
