# 高清展示渲染器

选定最终装配后，运行一次 `python -m renderer`。输入为平铺的 LDraw 装配，输出为 PNG 图片和可编辑的 Blender 场景。渲染器按输入重新构建场景，不读固定车型的 `geo.npz`，不调用生成模型或验证器。

验证器仍使用 [PyBullet 四视图](../verifier/views.py) 做主色和图文匹配。展示图的相机、灯光、材质与评分视图不同，不能混用。渲染成功仅表明生成了图片，不能据此认定车能正常行驶。

## 在已配置的 Windows 电脑上试跑

从仓库根目录运行。这个例子使用仓库里的双轴轮架，不需要额外的生成权重或 SigLIP 模型。网格查找优先使用 `--glb-dir`，之后是环境变量 `BRICKNET_DATA` 下的 `glb`。没有指定路径时先找项目内的 `.bricknet-data/glb`，仅含占位文件时尝试同级的 `../BrickNet/weights/glb`。

```powershell
.\run-renderer.cmd tests\models\two-axles-tyres.ldr --quality preview --views perspective
```

打开 `output/renderer/two-axles-tyres/perspective.png` 查看主图。同目录下的 `model.blend` 包含全部六台相机、灯光和零件，即使只导出一个视角也能在 Blender 中切换相机。

以下命令分别生成标准六视图和高清白底主图。将输入路径替换为选中的模型即可。

```powershell
.\run-renderer.cmd tests\models\two-axles-tyres.ldr --quality standard --views all --output output\renderer\standard
.\run-renderer.cmd tests\models\two-axles-tyres.ldr --quality high --views perspective --background white --output output\renderer\high
```

## 首次配置

使用独立的 Python 3.13 环境。Windows 启动脚本会选择根目录中的 `.bricknet-render-env`。验证器的 Python 3.12 环境无需改动。需要先拉取仓库的 BrickNet 子模块，渲染器从中读取零件名与别名表。

```powershell
git submodule update --init --recursive
py -3.13 -m venv .bricknet-render-env
& .\.bricknet-render-env\Scripts\python.exe -m pip install -r renderer\requirements.txt
$env:BRICKNET_DATA = "$PWD\.bricknet-data"
& .\.bricknet-render-env\Scripts\python.exe -m bricknet_render fetch-glbs
```

已有 GLB 零件库时跳过最后一行。零件目录按 `--glb-dir`、`BRICKNET_DATA/glb`、仓库根目录下的 `.bricknet-data/glb` 依次选用。指定了路径却缺少网格时会报告零件编号和预期路径。已激活渲染环境时可直接运行以下命令。

```bash
python -m renderer tests/models/two-axles-tyres.ldr --quality standard --output output/renderer/demo
python -m unittest renderer.test_renderer -v
```

## 参数与文件

| `--quality` | 宽 × 高 | Cycles 采样数 |
| --- | --- | ---: |
| `preview` | 800 × 600 | 8 |
| `standard`（默认） | 1920 × 1440 | 32 |
| `high` | 3840 × 2880 | 128 |

- `--views all` 默认输出 `perspective.png`、`front.png`、`rear.png`、`left.png`、`right.png`、`top.png`。也可以单独指定其中一个名称，省略扩展名。
- `--background studio` 默认给主图加摄影棚地面和接触阴影，正交视图用统一背景。白底用 `white`，透明底用 `transparent`，后者导出 RGBA。
- `--device cpu` 为默认设置。安装相应驱动且 Cycles 能识别显卡时可以使用 `--device gpu`。首次启动可能需要编译着色器。GPU 不可用时命令会失败。
- `--output` 指定本次输出目录，默认为当前目录下的 `output/renderer/<输入文件名去掉扩展名>`。再次运行会写入同名文件，其他视图的旧文件会保留。决策器应为每个任务使用独立目录。
- `--glb-dir` 直接指向存放 `3001.glb` 等零件文件的目录。

## 决策器调用

已接通的主流程可直接使用 `python -m pipeline run tests/models/two-axles-tyres.ldr --no-visual --render`。已有任务可用 `python -m pipeline render 任务目录` 单独补图。完整调用时机、预览、路径和重试规则见[决策器出图说明](../pipeline/rendering.md)。下方示例供单独调用模块时参考。

先按[交接文档](../HANDOFF.md)核对请求、报告和必检范围，只对最终选定的版本调用。示例使用仓库里的请求展示文件路径如何解析。实际接入时传入已选定的请求路径。调用方可在另一个 Python 环境运行这段代码。

```python
import json
import subprocess
import tempfile
from pathlib import Path

root = Path.cwd()
request = root / "tests/models/straight-roll.request.json"
q = json.loads(request.read_text(encoding="utf-8-sig"))
model = (request.parent / q["model_path"]).resolve()
dest = root / "output/renderer"
dest.mkdir(parents=True, exist_ok=True)
job = Path(tempfile.mkdtemp(prefix="render-", dir=dest))
python = root / ".bricknet-render-env/Scripts/python.exe"
subprocess.run([str(python), "-m", "renderer", str(model), "--quality", "standard",
                "--views", "perspective", "--output", str(job)], cwd=root, check=True)
display = {k: q[k] for k in ("request_id", "candidate_id", "version")}
display["image_path"] = str(job / "perspective.png")
print(display)
```

进程非零退出时不要显示本次目录中的部分结果或复用上一辆车的图。保留已选模型和机械结论，修正资源问题后可独立重试。示例的 `display` 仅用于调用方展示，v0.1 验证报告保持原样。

## 支持范围

- 支持 UTF-8 的平铺 `.ldr`，允许注释和 1 型零件记录。零件应在当前目录表中并有对应 GLB。多文件 MPD、嵌套子模型、镜像和非法位姿会报错。
- 前视图固定从 LDraw 的 +X 看向模型，后视图从 −X 看，左、右视图分别从 +Z 和 −Z 看，俯视图从 −Y 看。相机根据实际网格顶点自动取景。若模型作者使用其他车头方向，文件名只表示坐标方向。
- 使用 BrickNet-Render 的 LDraw 材质表和零件网格。普通黑色的独立轮胎按橡胶处理。透明件依赖输入颜色码，浅蓝色实心砖不会自动变成玻璃。零件编号从 0 开始，可在 Blender 对象属性 `ldraw_source_index` 中定位。
- 网格缩缝和 0.3 LDU 的倒角只用于显示。渲染器不重写输入模型、碰撞网格、请求或验证报告。
