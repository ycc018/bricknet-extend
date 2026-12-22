# BrickNet Extend · 可动积木四轮车

**在本地生成候选、验证、修复并重新验证。** 默认用 BrickNet 生成，也可以[换成自己的生成器](generators/README.md)，或者直接读入 `.path`、`.ldr`、`.jsonl`。每次运行独立保存模型、逐项报告、决策经过和最终入选版本。

[完整流程与命令](pipeline/README.md) · [生成器接口](generators/README.md) · [验证器 v0.1 交接与样例](HANDOFF.md) · [决策与修复规则](decision/README.md) · [标准预览与高清渲染](pipeline/rendering.md)

## 从这里开始

**用一句话生成小车**　Windows 用户双击 [启动小车生成.cmd](启动小车生成.cmd)，填写描述，点击「开始生成」。可以直接试用预填的红色小车示例。保留终端窗口，结束后会自动打开本次结果目录。先看 `README.md`，里面有验证结论、修复记录和成品链接。

「开始生成」调用 BrickNet，先尝试 1 次，未达目标时最多再整车采样 5 次。达到目标或用完预算就停止。默认关闭回滚，仍可在「更多设置」启用。随机种子留空时每次随机选取，填入历史任务记录的起始种子可按同一配置复跑。有可对比的试装方案时生成三维对比页。该窗口需要带 Tk 的 Python，文字生成还需本地权重和 CUDA。新环境见下方[安装步骤](#快速复现)。

**直接复验样例**　点窗口下方「红色成车」或「平底盘」，会按[双轴改装样例](experiments/c03-refit/README.md)自己的描述读取文件，重新执行机械与外观验证。两辆车都基于原始 C03 手工改装，单独计入文件复验。上方输入框、生成次数和种子只用于自由生成。两个入口共用「渲染设备」设置，未安装 Blender 渲染环境时选「不渲染」。

**改装上次的车**　如果上次任务已经停止，未选出合格车，但有只缺卡扣防脱证据的候选，点「改装已有任务…」，选择含 `state.json` 的原任务文件夹。程序对[适配的四种轮组](pipeline/README.md#从已停止的任务尝试双轴改装)换装贯穿轴，沿用原描述和偏好，在新目录重新验证。原装配、报告和生成成绩都会保留。

**回放已有卡丁车**　双击 [run-pipeline.cmd](run-pipeline.cmd) 复现两条修复路线。运行结束后打开终端打印的 `README.md` 和 `compare-C01.html`。只跑已有模型无需下载生成权重。

在项目根目录任选一条命令。跨平台可将 `.\run-pipeline.cmd` 换成 `python -m pipeline`。

~~~powershell
# 1. 带胎双轴正例，运行 13 项必检。合格模型在任务目录的 accepted/ 中
.\run-pipeline.cmd run tests/models/two-axles-tyres.ldr --no-visual

# 2. 复现卡丁车的静态穿插、换胎后推行触底、调整支座后缺防脱证据
.\run-pipeline.cmd run tests/models/n10-12101-0.path --prompt "A small blue go-kart with a steering wheel and four rubber tires." --compare

# 3. 与窗口相同的描述和采样预算，命令行用固定起始种子
.\run-pipeline.cmd run --prompt "A small red car with a front hood, a clear windshield, a cab and a roof. It has four black wheels on two parallel axles, two in front and two in the rear." --count 1 --rollbacks 0 --resamples 5 --seed 7201 --compare

# 4. 替换为演示用的固定双轴底盘，只按描述换色，不加载生成模型
.\run-pipeline.cmd run --generator generators.chassis:create --prompt "A blue car" --no-visual
~~~

需要成品图时，先按[渲染说明](pipeline/rendering.md)准备独立 Blender 环境与 GLB。给上述命令追加 `--render`，决策器只为最终入选版本出高清图。已有任务可用 `render` 单独补图，想查看任意候选则用 `preview`。

**交付条件**为同一版本的同一次综合报告中，13 项必检全部通过。只有通过的版本会进入 `accepted/`。程序正常结束也可能得到零辆合格车，查看 `output/pipeline/<任务>/README.md` 中的失败项和缺失证据。车身主色和图文匹配是排序偏好。自动验证走队友提交的原生 `0.1` 请求，旧版 `0.2` 待验任务可以用 `python -m pipeline resume 任务目录` 继续。

**待实物验证**单列在结果页。只有另外 12 项都通过、四个轮位证据齐全且唯一缺口为卡扣防脱力的当前版本才会列入。它们保持 `INCOMPLETE`，不增加合格数。停止搜索且没有正式合格车时，开启渲染会为这一组的首辆车生成标准预览。用 `.\run-pipeline.cmd review 任务目录 --render` 可以更新已停止任务的名单和预览，无需重新生成或验证。

~~~mermaid
flowchart TD
    A[描述或已有装配] --> B[可替换生成器或文件导入]
    B --> C[候选登记与去重]
    C --> D[验证器 · 结构、机械、静置、推行和可选外观]
    D --> E[决策器 · 核对完整报告和预算]
    E -->|全部必检通过| F[按偏好排序并保存合格模型]
    F -->|已达到交付目标| P[按配置输出高清图或登记待渲染]
    E -->|可定位的故障| G[局部试装或回滚续写]
    G -->|新版本| D
    E -->|允许补采样| B
    E -->|证据或预算不足| H[保留报告与未解决项]
    H -->|仅缺卡扣防脱证据| I[单列待实物验证，可出标准预览]
    I -->|手动选择改装，且轮组适配| J[保留车身，换装双轴]
    J --> K[新任务按原描述重新检查并独立选优]
~~~

## 当前进度

| 阶段 | 状态 | 当前能力 |
| --- | --- | --- |
| 文字生成候选 | 本地已跑通 | BrickNet 生成序列、导出 LDraw、渲染预览 |
| 静态结构 | 已实现 | 解析平铺装配、恢复完整连接图、检查连通、重复放置、穿插和可选轮数 |
| 机械约束 | 已实现 | 检查十字轴的对齐与插入量，划分刚体，追踪锁死路径，区分车轮关节与附属铰链 |
| 单轴运动 | 已实现 | 测量双向限位和轴向游隙，扫描 360°，区分初始穿插和转动途中受阻 |
| 候选决策 | 已接通 | 批量验收、局部试装、回滚、补采样、版本切换与预算控制 |
| 双轴改装 | 按需运行 | [四种卡扣轮组](pipeline/README.md#从已停止的任务尝试双轴改装)可按原任务描述换轴复验，保留原始报告 |
| 生成器适配 | 已接通 | 统一首批生成、回滚和补采样调用。可用装配序列或平铺 LDraw |
| 特殊连接 | 已覆盖几何检查 | 检查轮销卡扣、圆孔与销、轮毂自带圆柱轴的套入量及拔出路径。实际保持力仍需实测 |
| 验证器文件接口 | v0.1 可联调 | 读取请求及相对路径模型，按需返回 15 类检查的逐项结论与证据，单列未支持的项目 |
| 第一阶段实验 | 已完成 | [50 个生成装配](experiments/phase1/generated50/README.md)逐项验证、网格交叉检查和加密采样，50 份报告通过 v0.1 格式校验 |
| 第二阶段静置仿真 | 已实现简单转轴模型 | [水平面重力、支撑稳定性、各轮接地及底盘间隙](experiments/phase2/README.md) |
| 第三阶段直行滚动 | 已实现简单转轴模型 | [前进距离、滑移、偏航、横移和动态倾角](experiments/phase3/README.md) |
| 第四阶段外观验证 | 已实现四视角筛查 | [可见车身主色、图文匹配分和逐视角证据](experiments/phase4/README.md) |
| 第五阶段验证器评估 | 已完成固定样本复测 | [50 个装配的失败归因、穿插复核、参数敏感性和接口回归](experiments/phase5/README.md) |
| 最终模型展示 | 已接通决策器 | [标准预览、高清主图、五张正交图、可编辑场景与独立重试](pipeline/rendering.md) |

与决策器对接时可先看[验证器能力清单](verifier/能力清单.md)和 [v0.1 调用说明](verifier/README.md)。输入请求 JSON 时返回接口报告，直接输入 LDraw 时保留原始诊断格式。

## 项目结构

| 目录 | 用途 | 当前状态 |
| --- | --- | --- |
| [requirements_parser/](requirements_parser/) | 识别简单车身颜色描述，设置可选图文评分 | 可运行 |
| [BrickNet/](https://github.com/kulits/BrickNet/tree/23ddd7b1b8759d4c0b20b2a920beef4f8129f82d) | 生成候选并导出 LDraw | 上游 Git 子模块 |
| [generators/](generators/) | 统一调用协议、BrickNet 适配和无生成权重的替换示例 | 可运行 |
| [candidate_pool/](candidate_pool/) | 带颜色的装配去重、候选编号、版本与请求管理 | 可运行 |
| [verifier/](verifier/) | 独立检查装配，输出逐项结论和故障位置 | 阶段一至四可运行 |
| [decision/](decision/) | 根据验证结果、历史和预算选择下一步 | 可运行 |
| [repair/](repair/) | 多路线局部试装与比较 | 可运行 |
| [pipeline/](pipeline/) | 调度候选切换、补采样、修复和复验 | 可运行 |
| [renderer/](renderer/) | 从选中的平铺 LDraw 装配生成展示图和 Blender 场景 | 可独立运行或由决策器调用 |
| [tests/](tests/) 和 [axis-review/](axis-review/) | 自动化测试、手工对照模型和实验记录 | 可运行 |
| [experiments/phase1/](experiments/phase1/) | 50 个生成装配、批量验证、几何对照和参数实验 | 可复现 |
| [experiments/phase5/](experiments/phase5/) | 跨阶段评估、逐对网格证据和鲁棒性复测 | 可复现 |
| [.bricknet-data/](.bricknet-data/) | Windows 脚本使用的碰撞网格 `cvx/`、渲染资源 `glb/`、生成权重 `models/` | 仅目录 |
| [output/](output/) | 主流程输出在 `pipeline/`，独立工具保留各自的子目录 | 仅目录 |

## 快速复现

首次克隆时一并拉取上游 BrickNet。已有本仓库的用户可在根目录执行 `git submodule update --init --recursive`。子模块固定在本地验证过的 BrickNet 0.1.1 提交 `23ddd7b`。

```bash
git clone --recurse-submodules https://github.com/ycc018/bricknet-extend.git
cd bricknet-extend
```

在项目根目录运行以下命令。建议使用 Python 3.12 和独立环境。前三阶段只需碰撞网格。外观检查另需 GLB 网格和渲染依赖，图文评分另需本地 SigLIP 2 权重。验证器无需下载生成模型。

```bash
python -m pip install ./BrickNet networkx pyyaml pillow
python -m bricknet fetch-meshes
python -m verifier tests/models/arm-blocked.request.json -o output/verifier/report.json
python -m verifier axis-review/round-round.ldr -o output/verifier/round-round.json
python -m verifier tests/models/two-axles.ldr --wheels 4
python -m pipeline run tests/models/n10-12101-0.path --no-visual --compare
python -m verifier tests/models/two-axles-tyres.request.json -o output/verifier/tyres.json
python -m experiments.phase1.generated --gravity
python -m unittest discover -s tests -v
```

Windows 启动脚本按顺序查找根目录的 `.bricknet-env`、`.venv`、相邻的 `../BrickNet/.venv` 和系统 Python。已设置的 `BRICKNET_DATA` 优先。否则依次检查 `.bricknet-data/cvx`、`../BrickNet/weights/cvx` 和 BrickNet 的用户数据目录。要让网格跟随项目，在运行下载命令前用 PowerShell 执行 `$env:BRICKNET_DATA = "$PWD\.bricknet-data"`。

- 只做机械复验时加 `--no-visual`。需要视觉时再准备 [GLB 和 SigLIP 2](experiments/phase4/README.md)。缺少网格或权重会在相应偏好项中标记证据不足。
- 本机从文字生成还需要 CUDA、PyTorch、Transformers、PEFT、Accelerate 及 [BrickNet 的三组权重](generators/README.md)。这些文件和本机运行结果均不提交到 Git。
- 仅调试旧版手动请求或导入外部报告，可用 [run-decision.cmd](decision/run.md)。单独检查装配继续使用 [run-verifier.cmd](run-verifier.cmd)。

## 渲染最终模型

验证器继续使用原有的 320 × 320 四视图评分。请先按[高清渲染说明](renderer/README.md)准备独立 Python 3.13 环境和 GLB 零件库。通过决策器出图时，`--render` 只在任务达到交付目标后调用 Blender。结果见任务目录的 `README.md` 和 `display.json`。失败后可以[单独补图或重试](pipeline/rendering.md)。

```powershell
.\run-pipeline.cmd run tests/models/two-axles-tyres.ldr --no-visual --render
```

只调试渲染器时，可直接传入 LDR 导出标准六视图。

```powershell
.\run-renderer.cmd tests\models\two-axles-tyres.ldr --quality standard --views all
```

结果在 `output/renderer/two-axles-tyres/`。主图为 `perspective.png`，可编辑场景为 `model.blend`。只需主图时使用 `--views perspective`。此步骤不改变验证报告和机械判定。

## 第五阶段验证器评估

沿用原来的 50 个生成装配，每个检查 13 项必检条件，外观另计。按静态穿插、轮数、接地的顺序，每个模型只归入一组。42 个有静态穿插，另有 4 个轮数不符、2 个接地失败。剩下的 01 和 35 缺少可独立验证的转轴，需复核。暂时从统计中移除防脱检查，仍是 48 个失败、2 个待复核。

现有开发组和测试组的已标注几何对照各有 52 例，默认值均符合预期。本轮保留现有阈值。详细结果、限制和运行命令见[第五阶段报告](experiments/phase5/README.md)。

## 第四阶段外观验证

准备好[外观资源](experiments/phase4/README.md)后，运行以下命令。报告会在同目录的 `visual.views/` 中保留四幅 PNG。带胎双轴轮架的 15 项检查均通过，其中车身主色为红色，四视图平均匹配分约 0.959。

```powershell
.\run-verifier.cmd tests\models\visual.request.json -o output\verifier\phase4\visual.json
```

固定样例的 13 项必检沿用阶段三。50 个模型都检查图文匹配，其中 40 个还指定车身颜色。实验将两项外观要求列为偏好。外观证据不改变必检结论，机械检查失败也能保留视图和评分。

## 第三阶段直行滚动

运行 `python -m verifier tests/models/straight-roll.request.json` 验证完整 13 项。也可用 `python -m experiments.phase1.generated --roll` 重放 50 个样例。仅在静置与接地都通过且轮组可动时进行单次水平推行。详见[阶段三报告](experiments/phase3/README.md)。

## 第二阶段静置仿真

在请求中加入 `stability` 和 `ground_contact`，或直接对平铺 LDraw 加 `--gravity`。沿用阶段一刚体与转轴，使用 PyBullet 在水平面释放并测量静止姿态。默认单独调用 LDraw 的检查范围不变。

[带胎双轴轮架](tests/models/two-axles-tyres.request.json)的 12 项检查全部通过，底盘离地约 9 LDU。原始裸轮架也能站稳，但底板接地。复用原来的 50 个生成模型，42 个初态存在穿插，2 个刚体划分未确定，6 个完成静置仿真。合并 12 项必检结果后，48 个失败、2 个待复核。见[阶段二报告](experiments/phase2/README.md)。

## 第一阶段实验

**本次固定测试 50 个不同的 BrickNet 生成装配。** 每种描述 10 个，统一要求 4 个轮位并检查轮组的 360° 旋转。46 个至少有一项明确失败，4 个待复核，没有模型通过全部十项要求。42 个有静态穿插，22 个轮数不符，10 个有重复放置，三类可以重叠。详见[样例与结果](experiments/phase1/generated50/README.md)。

在仓库根目录运行 `python -m experiments.phase1.generated`，可在 `output/phase1-50/reports/` 下查看 `results.csv`、`metrics.json` 和每个编号的模型、请求及 v0.1 报告。无需重新生成模型。

自动化测试覆盖验证器、文件接口、静置仿真、直行滚动、外观验证和实验统计。下表只列阶段一几何对照。

| 输入 | 结果 | 关键证据 |
| --- | --- | --- |
| [双圆孔](axis-review/round-round.ldr) | PASS | 两个刚体、一个旋转关节，181 个姿态通过 |
| [十字孔](axis-review/round-cross.ldr) | FAIL | 静态无穿插，固定路径 1 → 0 → 2 → 3 锁轴 |
| [单侧缺轴套](tests/models/missing-bush.ldr) | FAIL | 负方向先失去支撑 |
| [短底板](tests/models/arm-clear.ldr) | PASS | 转臂可以扫完整圈 |
| [长底板](tests/models/arm-blocked.ldr) | FAIL | 96° 通过，98° 首次检测到转臂 5 与底板 0 干涉 |
| [双轴四轮架](tests/models/two-axles.ldr) | PASS | 两根独立车轴，每根带两个轮毂 |
| 四轮架零件 5 的 Z 坐标从 31 改为 38 | UNKNOWN | 插入长度仍为 20 LDU，游隙约 9 LDU，超过复核阈值 |
| 四轮架零件 5 的 Z 坐标从 31 改为 58.5 | UNKNOWN | 仅插入 1 LDU，暂不合并轮毂与车轴，另一根车轴通过 |
| [卡扣轮位](tests/models/wheel-clip.ldr) | UNKNOWN | 套入 10 LDU，旋转通过，实际防脱能力未标定 |
| 同一卡扣轮位向外移 2 LDU | FAIL | 轮毂和轮胎一起外移，卡扣超出轮销有效段 1 LDU |

[首轮参数实验](experiments/phase1/README.md)发现统一容差会混淆侧壁重叠和轮胎配合。现用 0.5 LDU 检查普通零件，直接有效配合采用 1 LDU，保留超出普通阈值的配合证据。运动容差为 1 LDU，旋转、轴向步长为 2° 和 2 LDU。离散采样可能遗漏窄区间干涉，卡扣和销的几何阻挡无法给出实际保持力。

## 代码与报告

- [验证器说明](verifier/README.md) 和 [参数配置](verifier/config.yaml) 介绍运行方式、状态和适用边界。
- [几何与拓扑](verifier/topology.py)、[约束推断](verifier/constraints.py)、[运动扫描](verifier/motion.py) 和[静置仿真](verifier/gravity.py)分别输出可核对的证据。
- [多视图渲染](verifier/views.py)生成可见像素和预览图，[外观验证](verifier/visual.py)分别判断主色与图文匹配。
- [测试代码](tests/test_verifier.py) 和 [单轴对照记录](axis-review/README.md) 可用于复核结论。
- [生成脚本](run-bricknet.cmd) 使用上游子模块，需要另行准备生成权重和渲染环境。仓库不包含本地虚拟环境、模型权重、网格和运行输出。

报告中 `FAIL` 表示明确失败，`UNKNOWN` 表示证据不足，`SKIPPED` 表示前提不满足而跳过。只有必检项全部通过才返回 `PASS`。零件编号从 0 开始，按当前模型的零件行顺序排列。
