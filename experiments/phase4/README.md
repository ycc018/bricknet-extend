# 阶段四 · 多视图主色与外观验证

阶段四新增 `body_color` 和 `appearance`。两项共用四张视图，分别返回车身颜色证据和整车图文匹配分。沿用 v0.1 的请求与报告结构。验证器不在内部合并偏好和必检结果。

## 如何复测

已准备好项目环境时，在仓库根目录执行以下命令。

```powershell
.\run-verifier.cmd tests\models\visual.request.json -o output\verifier\phase4\visual.json
$env:PATH = "$PWD\.bricknet-env\Library\bin;$env:PATH"
$env:BRICKNET_DATA = "$PWD\.bricknet-data"
$env:MKL_THREADING_LAYER = "SEQUENTIAL"
& .\.bricknet-env\python.exe -B -m experiments.phase1.generated --visual
& .\.bricknet-env\python.exe -B -m unittest discover -s tests
```

本地 Windows 环境的 conda MKL 与 PyTorch 自带不同的 OpenMP 运行库。直接调用 Python 前设置上面的 MKL 变量，避免载入冲突。`run-verifier.cmd` 已在脚本进程中设置，不改变系统配置。

- [带胎双轴请求](../../tests/models/visual.request.json)的 14 项必检与 1 项偏好全部通过。四视图平均匹配分为 0.959。结果在 `output/verifier/phase4/visual.json`，图片在相邻的 `visual.views/`。
- 批量复测复用[原来的 50 个模型](../phase1/generated50/README.md)，输出到 `output/phase4-50/reports/`。每个编号下有 `model.ldr`、`request.json`、`report.json` 和 `views/`。报告里的图片路径相对报告所在目录。
- `results.csv` 的 `status` 和 `reasons` 只统计必检，颜色和外观另列。无颜色要求时对应列留空。`metrics.json` 的 `preferred` 汇总偏好，`scored` 统计成功获取匹配分的样例数。

## 新环境需要哪些资源

先按[仓库安装说明](../../README.md)准备 BrickNet、碰撞网格和基础依赖。在验证器环境中安装渲染依赖。GLB 与碰撞网格共用 `BRICKNET_DATA`，已有 GLB 时直接复用。若缺少 GLB，可在独立的 BrickNet-Render 环境中执行 `python -m bricknet_render fetch-glbs`。验证时不启动 Blender。

```powershell
$env:BRICKNET_DATA = "$PWD\.bricknet-data"
python -m pip install trimesh pillow
```

仅图文匹配需要 PyTorch、Transformers 和模型。下面的下载命令在已激活的验证器环境中运行一次。验证代码从本地加载，不上传模型或图片，不在检查过程中联网。

```powershell
python -m pip install torch transformers==4.57.6
hf download google/siglip2-base-patch16-224 config.json preprocessor_config.json special_tokens_map.json tokenizer_config.json tokenizer.json model.safetensors --revision 75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2 --local-dir "$env:BRICKNET_DATA\models\siglip2-base-patch16-224"
```

本次使用 Python 3.12、PyBullet 3.2.7、trimesh 5.2.5、Pillow 13.0.0、PyTorch 2.10.0+cu126 和本机显卡。权重文件大小为 1,500,800,904 字节，SHA-256 为 `612923381c76ec5a9bed335d1c48827e3f2e506ac31b044b63b2031fadee6a0b`。模型和 GLB 均不入库。

## 判定依据

1. **多视图**　按输入的 LDraw 位姿放置 GLB 三角面，保留零件内部的独立材质。PyBullet TinyRenderer 从四个斜上方视角各输出一张 320 × 320 图和一张分割图。视角名中的 `xp`、`xm`、`zp`、`zm` 分别表示从 X、Z 轴的正侧或负侧观察，不假定车头方向。隐藏的表面不计数。每个视角记录可见零件、轮件和投影像素数。
2. **主色**　从投影中排除已识别的轮件、轮胎、车轴及轮盖。其他可见部件近似作为车身，组合轮件整体排除。透明和无法解析的材质只计入面积分母。基础色按色系归并，例如深蓝计入蓝色。车身至少占整车可见面积的 10% 才用该视角判色。同一颜色须在至少两个有效视角中占比超过 50%，且合计占比也超过 50%。出现另一个占多数的颜色时返回冲突。两项面积阈值见 [config.yaml](../../verifier/config.yaml)。
3. **图文匹配**　按[上游评测脚本](../../BrickNet/eval/siglip2.py)的匹配分计算方式，改用本地 SigLIP 2 Base 224。对每个视角的图文 logit 取 sigmoid，输出逐图分、均值和极值。实验把 `appearance.min_score` 设为 0.5。四张图都达标才通过，都低于阈值才失败，其余为未知。省略阈值时只记录分数并返回 `UNKNOWN / SCORE_ONLY`。没有全局默认的图文验收线。
4. **独立运行**　解析失败则跳过依赖模型的检查。缺少 GLB 时报告相关零件，缺少本地图文权重时只影响 `appearance`。穿插、缺轮或无法仿真均不阻断能执行的视觉检查。

## 本次 50 个样例的结果

| 检查 | 请求数 | PASS | FAIL | UNKNOWN |
| --- | ---: | ---: | ---: | ---: |
| 车身主色 | 40 | 11 | 24 | 5 |
| 图文匹配 | 50 | 10 | 32 | 8 |
| 前三阶段的 13 项必检合计 | 50 | 0 | 48 | 2 |

每组 10 个模型。红色小车、蓝色赛车、黄色卡车和绿色越野车按原描述请求主色。另 10 个底盘没有颜色要求。所有模型都按原英文描述评分。本批把两项外观检查列为偏好，方便与阶段三比较。50 份报告通过接口草案的 `check_contract.py` 校验。前 13 项逐项证据与阶段三完全相同。01 和 35 待复核，其他 48 个至少有一项必检失败。

| 复核对象 | 结果与解释 |
| --- | --- |
| 01 | 红色轮毂被排除，车身为灰色。要求红色时明确失败。 |
| 04 | 模型有穿插且未达到四轮要求，车身仍可判为绿色。 |
| 07、32、48 | 混色或透明件使主色缺少足够证据。 |
| 27、36 | 两个视角偏黑，另两个偏蓝或偏红。主色未知，图文匹配通过。 |
| 接口草案小车 | 原 8 项必检全部通过，红色占可见车身面积的 76.55%，颜色偏好通过。 |

**对照试验**　在同一个带胎双轴轮架上，只把英文描述中的 red 换成 blue，平均匹配分从 0.893 降至 0.043。把错误颜色放在偏好中时，接口校验仍将满足必检的候选判为合格，改成必检则失败。

**边界**　这 50 个样例没有逐例人工外观标签，表中记录的是阈值筛查分布，无法据此计算视觉准确率。图文分数受语言、措辞和角度影响，不能用来证明轮数、驾驶室等细节或机械性能。预览使用近似颜色，透明件按遮挡处理，不模拟透射。输入方向错误、严重遮挡和混色应结合保留的视图复核。
