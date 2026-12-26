# BrickNet Extend · 可动积木四轮车

输入一句描述或已有的积木装配，在本地生成候选、检查机械结构、试装修复并重新验证。每次运行都保留原车、修改版本、证据和实际用量。

[使用说明](pipeline/README.md) · [生成器接口](generators/README.md) · [验证器](verifier/README.md) · [决策器](decision/README.md) · [机器检查与实验](experiments/vehicle-study.md) · [高清渲染](pipeline/rendering.md)

## 从这里开始

Windows 用户双击 [启动小车生成.cmd](启动小车生成.cmd)，点「卡丁车」填入示例，或输入“一辆黄色皮卡，有四个黑色轮胎”，点击「开始生成」。示例文本可以编辑。切到自由生成时，未编辑的示例会换成对应英文。已有文件可以点「导入模型…」。结束后会自动打开本次的离线结果页。新电脑请先按[安装步骤](#快速复现)配置环境，用 `.\run-pipeline.cmd doctor` 检查本机资源。

**中英文评分**　点击内置中文示例，会在「图文评分」一栏填入对应英文。可编辑或清空。改写原需求后，旧译文自动清除。自写的描述默认用原文评分。评分用语不改变生成需求、车身颜色、指定部件或机械判定。

**课堂演示**　双击 [打开成果演示.cmd](打开成果演示.cmd)。依次查找 `output/overview/index.html`、`output/collection/index.html` 和 `output/showcase/index.html`。如果都没有，脚本会用两辆原车文件和五种结构化车型完成机械演示。若拿到打包好的演示 ZIP，解压整个目录，直接打开其中的 `index.html` 即可，无需安装 Python。

**检查电脑**　双击 [检查运行环境.cmd](检查运行环境.cmd) 查看哪些功能可以使用。它只读取当前环境，不下载或安装软件。没有模型权重时也可以用结构化生成和已有文件复验。

**复验四辆精选车**　双击 [复验精选小车.cmd](复验精选小车.cmd)，从保存的模型输出还原 35 号白色警车、01 号蓝色白顶小车和两辆橙色赛车，重新生成综合报告。不需要语言模型权重。只做机械检查可运行 `python -m experiments.selected --no-visual`，只看警车可追加 `--case 35`。[复现说明](experiments/vehicle-study.md#复验精选车辆)

| 入口 | 适合做什么 | 需要的资源 |
| --- | --- | --- |
| 结构化生成 · 窗口默认 | 用中英文选择小轿车、跑车、警车、卡丁车或皮卡，生成一或两种轴距 | Python 和碰撞网格，生成不使用语言模型 |
| 混合生成 | 固定四轮底盘，让 BrickNet 搭车身，适合观察模型在结构约束下的生成效果 | 同自由生成，另需底盘网格 |
| 预装部件 | 在底盘上先放置车型关键部件，模型再续写至少四个能装上的新零件 | 同混合生成 |
| BrickNet 自由生成 · 命令行默认 | 用英文描述生成新的装配序列，研究生成失败、修复和回滚 | 本地 Qwen3-0.6B、BrickNet PT 与 SFT 权重、CUDA |
| 文件复验 | 导入 `.path`、`.ldr`、`.jsonl`，对已有车做同样的检查 | 基础环境，不需要下载生成权重 |

窗口的「更多设置」可调首批数量、随机种子、修复、主色和渲染设备。「验证主色和图文匹配」与 Blender 高清出图可以独立开关。三种使用语言模型的模式在窗口默认首批 1 次、最多补采样 5 次、回滚 0 次。勾选「外观不符时继续补采样」会保留机械合格车，使用剩余预算尝试更符合描述的车。窗口默认开启机械改装与按需求改色。命令行需显式加 `--mechanical --paint` 才启用这两项。

**实测结果**　两批分别固定 5 条需求，每条尝试 8 次。下表的分母均为 40，含生成不完整和装配失败的尝试。未重训模型。

| 批次与条件 | BrickNet 自由生成 | 混合生成 | 预装部件 |
| --- | ---: | ---: | ---: |
| 开发组，通过 13 项机械检查 | 2 | 19 | 10 |
| 开发组，且主色、图文和指定部件证据均通过 | 0 | 0 | 3 |
| 新描述与新种子，通过 13 项机械检查 | 1 | 27 | 13 |
| 新描述与新种子，且主色、图文和指定部件证据均通过 | 0 | 0 | 1 |

混合生成在两批中得到的机械合格车最多。新描述组里，通过所有已检查条件的是预装组 35 号白色警车。预装和部件识别共享部分拼法，指定部件的证据不能证明模型独立理解了整句需求。两批都是有限车型的仿真，详见[原始记录与复现方法](experiments/vehicle-study.md)。

**已有样例**　直接双击 [run-pipeline.cmd](run-pipeline.cmd) 回放卡丁车。也可在启动窗口选择「红色成车」「平底盘」，按[固定描述复验](experiments/c03-refit/README.md)。对已经停止且只有卡扣或销轴防脱缺证据的任务，点「改装已有任务…」并选择含 `state.json` 的目录，新车会单独验证。

**结果页**　选择候选和版本，切到「三维模型」，用「零件定位」查看穿插的两件或一整组轮轴。拖动「拆解」看内部结构。「推行回放」采用本次物理仿真记录。合格车可以下载 LDraw，具备展示网格时还会导出静态和带动画的 GLB。点击「实验记录」可查看 Markdown，原始判定保存在 `reports/`。

**未选出合格车时**　页面会说明序列是否生成完整、哪一版有哪些故障或证据缺口。遇到「只缺车轮防脱证据」，可按提示尝试独立双轴改装。受保护的任务不会建议换轴。

**回滚实验**　想看为什么局部故障消失后仍要重新验车，可以运行 `python -m experiments.rollback_review --out output/rollback.html`，按原车对照两个回滚位置和直接改装的结果。详见[收益函数与完整复验](decision/experience.md)。

**故障对照**　运行 `python -m experiments.fault_review --out output/faults.html`，按批次和生成方式查看原始故障、缺失证据、实际操作与复验结果。页面另列 30 种机械故障、10 种局部操作和 4 类单故障对照。可在「规则目录」里点有记录的故障名定位样本。详见[如何统计](experiments/vehicle-study.md#从故障目录追到原始样本)。

在仓库根目录运行，跨平台可把 `.\run-pipeline.cmd` 换成 `python -m pipeline`。

~~~powershell
# 1. 检查本地依赖与权重文件，不下载资源
.\run-pipeline.cmd doctor

# 2. 运行两种轴距并比较，只做机械检查
.\run-pipeline.cmd run --generator builder --prompt "一辆黄色皮卡" --count 2 --no-visual

# 3. 用原车文件重放碰撞、换轴和改色，保留所有复验记录
.\run-pipeline.cmd run tests/models/blue-tilted.ldr --prompt "A small blue car with an open cockpit." --mechanical --paint

# 4. 用本地神经网络从一句话开始，保留已验证过的种子和描述
.\run-pipeline.cmd run --generator bricknet --prompt "A small blue car with an open cockpit, one seat, a steering wheel and exposed studs on the hood. It has four black wheels on two parallel axles." --seed 823997933 --mechanical --paint --seconds 1200

# 5. 固定双轴底盘，尝试让模型搭车身
.\run-pipeline.cmd run --generator hybrid --prompt "A small orange sports car with a black rear spoiler and four black wheels." --seed 971031 --resamples 2 --mechanical --paint --seconds 1200

# 6. 为已完成的多次任务生成离线总览，包含未通过的任务
.\run-pipeline.cmd gallery output/pipeline --zip output/车辆演示.zip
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
    E -->|可定位的故障或已授权的改色| G[局部试装、换轴或回滚续写]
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
| 文字生成候选 | 本地已跑通 | BrickNet 自由采样、混合生成、预装部件续写、五种车型的参数化装配，均导出 LDraw |
| 静态结构 | 已实现 | 解析平铺装配、恢复完整连接图、检查连通、重复放置、穿插和可选轮数 |
| 机械约束 | 已实现 | 检查十字轴的对齐与插入量，划分刚体，追踪锁死路径，区分车轮关节与附属铰链 |
| 单轴运动 | 已实现 | 测量双向限位和轴向游隙，扫描 360°，区分初始穿插和转动途中受阻 |
| 候选决策 | 已接通 | 30 条细分诊断规则、10 类局部操作、整组换轴和主色调整，支持[回滚收益估计](decision/experience.md) |
| 双轴改装 | 按需运行 | 按[支承与底板位置](pipeline/README.md#从已停止的任务尝试双轴改装)匹配卡扣或销轴轮组，用新版本重新验车 |
| 生成器适配 | 已接通 | 统一首批生成、回滚和补采样调用。可用装配序列或平铺 LDraw |
| 特殊连接 | 已覆盖几何检查 | 检查轮销卡扣、圆孔与销、轮毂自带圆柱轴的套入量及拔出路径。实际保持力仍需实测 |
| 验证器文件接口 | v0.1 可联调 | 读取请求及相对路径模型，按需返回 15 类检查的逐项结论与证据，单列未支持的项目 |
| 第一阶段实验 | 已完成 | [50 个生成装配](experiments/phase1/generated50/README.md)逐项验证、网格交叉检查和加密采样，50 份报告通过 v0.1 格式校验 |
| 第二阶段静置仿真 | 已实现简单转轴模型 | [水平面重力、支撑稳定性、各轮接地及底盘间隙](experiments/phase2/README.md) |
| 第三阶段直行滚动 | 已实现简单转轴模型 | [前进距离、滑移、偏航、横移和动态倾角](experiments/phase3/README.md) |
| 第四阶段外观验证 | 已实现四视角筛查 | [可见车身主色、图文匹配分和逐视角证据](experiments/phase4/README.md) |
| 第五阶段验证器评估 | 已完成固定样本复测 | [50 个装配的失败归因、穿插复核、参数敏感性和接口回归](experiments/phase5/README.md) |
| 最终模型展示 | 已接通决策器 | [离线三维、碰撞定位、轮组拆解、真实仿真回放、高清图和 Blender 场景](pipeline/rendering.md) |

与决策器对接时可先看[验证器能力清单](verifier/能力清单.md)和 [v0.1 调用说明](verifier/README.md)。输入请求 JSON 时返回接口报告，直接输入 LDraw 时保留原始诊断格式。

## 项目结构

| 目录 | 用途 | 当前状态 |
| --- | --- | --- |
| [requirements_parser/](requirements_parser/) | 识别车身主色、座位等需求，定位已知部件组合，设置可选图文评分 | 可运行 |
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
git clone --recurse-submodules --branch feature/decision https://github.com/ycc018/bricknet-extend.git
cd bricknet-extend
```

在项目根目录运行以下命令。建议使用 Python 3.12 和独立环境。前三阶段只需碰撞网格。外观检查另需 GLB 网格和渲染依赖，图文评分另需本地 SigLIP 2 权重。验证器无需下载生成模型。

```bash
python -m pip install ./BrickNet networkx pyyaml pillow trimesh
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
- 用 BrickNet 自由生成、混合生成和预装部件还需要 CUDA、PyTorch、Transformers、PEFT、Accelerate 及 [BrickNet 的三组权重](generators/README.md)。权重、网格和本机运行目录均不提交到 Git。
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

## 机械改装实验

[逐车回放与新批次验证](experiments/vehicle-study.md)记录修复前后通过数、缺失证据和预算。开发回归集的 50 辆车从 0 辆通过增加到 12 辆通过，另有 8 辆的通过项增加。回滚的[768 条续写记录](decision/experience.md)用于估计阶段一命中概率，不能代替整车复验。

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
