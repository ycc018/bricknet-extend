# BrickNet Extend · 可动乐高结构验证

**决策器联调从[交接文档](HANDOFF.md)开始。** [下载 v0.1.0 离线样例包](https://github.com/ycc018/bricknet-extend/releases/tag/v0.1.0)后可直接读取 50 份验证报告。成功路径请使用仓库里的带胎双轴正例。

给定一个没有运动标注的 LDraw 装配，判断哪些零件一起运动、车轴有没有被锁死、是否会滑出支撑，以及旋转时会撞到哪里。项目基于 [BrickNet](https://github.com/kulits/BrickNet)，当前重点是独立转轴的机械验证。

## 当前进度

| 阶段 | 状态 | 当前能力 |
| --- | --- | --- |
| 文字生成候选 | 本地已跑通 | BrickNet 生成序列、导出 LDraw、渲染预览 |
| 静态结构 | 已实现 | 解析平铺装配、恢复完整连接图、检查连通、重复放置、穿插和可选轮数 |
| 机械约束 | 已实现 | 检查十字轴的对齐与插入量，划分刚体，追踪锁死路径，区分车轮关节与附属铰链 |
| 单轴运动 | 已实现 | 测量双向限位和轴向游隙，扫描 360°，区分初始穿插和转动途中受阻 |
| 特殊连接 | 已覆盖几何检查 | 检查轮销卡扣、圆孔与销、轮毂自带圆柱轴的套入量及拔出路径。实际保持力仍需实测 |
| 验证器文件接口 | v0.1 可联调 | 读取请求及相对路径模型，按需返回 15 类检查的逐项结论与证据，单列未支持的项目 |
| 第一阶段实验 | 已完成 | [50 个生成装配](experiments/phase1/generated50/README.md)逐项验证、网格交叉检查和加密采样，50 份报告通过 v0.1 格式校验 |
| 第二阶段静置仿真 | 已实现简单转轴模型 | [水平面重力、支撑稳定性、各轮接地及底盘间隙](experiments/phase2/README.md) |
| 第三阶段直行滚动 | 已实现简单转轴模型 | [前进距离、滑移、偏航、横移和动态倾角](experiments/phase3/README.md) |
| 第四阶段外观验证 | 已实现四视角筛查 | [可见车身主色、图文匹配分和逐视角证据](experiments/phase4/README.md) |
| 第五阶段验证器评估 | 已完成固定样本复测 | [50 个装配的失败归因、穿插复核、参数敏感性和接口回归](experiments/phase5/README.md) |

与决策器对接时可先看[验证器能力清单](verifier/能力清单.md)和 [v0.1 调用说明](verifier/README.md)。输入请求 JSON 时返回接口报告，直接输入 LDraw 时保留原始诊断格式。

## 项目结构

| 目录 | 用途 | 当前状态 |
| --- | --- | --- |
| [requirements_parser/](requirements_parser/) | 解析自然语言中的必检条件和外观偏好 | 预留 |
| [BrickNet/](https://github.com/kulits/BrickNet/tree/23ddd7b1b8759d4c0b20b2a920beef4f8129f82d) | 生成候选并导出 LDraw | 上游 Git 子模块 |
| [candidate_pool/](candidate_pool/) | 结构去重、候选编号和版本管理 | 预留 |
| [verifier/](verifier/) | 独立检查装配，输出逐项结论和故障位置 | 阶段一至四可运行 |
| [decision/](decision/) | 根据验证结果、历史和预算选择下一步 | 预留 |
| [repair/](repair/) | 局部修复后生成新版本 | 预留 |
| [pipeline/](pipeline/) | 调度候选切换、补采样、修复和复验 | 预留 |
| [tests/](tests/) 和 [axis-review/](axis-review/) | 自动化测试、手工对照模型和实验记录 | 可运行 |
| [experiments/phase1/](experiments/phase1/) | 50 个生成装配、批量验证、几何对照和参数实验 | 可复现 |
| [experiments/phase5/](experiments/phase5/) | 跨阶段评估、逐对网格证据和鲁棒性复测 | 可复现 |
| [.bricknet-data/](.bricknet-data/) | Windows 脚本使用的碰撞网格 `cvx/`、渲染资源 `glb/`、生成权重 `models/` | 仅目录 |
| [output/](output/) | 生成文件写入 `bricknet/`，验证报告可写入 `verifier/` | 仅目录 |

预留目录中的 README 说明模块职责。当前生成和验证可以分别运行，自动选车与修复流程尚未接通。

## 快速复现

首次克隆时一并拉取上游 BrickNet。已有本仓库的用户可在根目录执行 `git submodule update --init --recursive`。子模块固定在本地验证过的 BrickNet 0.1.1 提交 `23ddd7b`。

```bash
git clone --recurse-submodules https://github.com/ycc018/bricknet-extend.git
cd bricknet-extend
```

在项目根目录运行以下命令。建议使用 Python 3.12 和独立环境。前三阶段只需碰撞网格。外观检查另需 GLB 网格和渲染依赖，图文评分另需本地 SigLIP 2 权重。验证器无需下载生成模型。

```bash
python -m pip install ./BrickNet networkx pyyaml
python -m bricknet fetch-meshes
python -m verifier tests/models/arm-blocked.request.json -o output/verifier/report.json
python -m verifier axis-review/round-round.ldr -o output/verifier/round-round.json
python -m verifier tests/models/two-axles.ldr --wheels 4
python -m verifier tests/models/two-axles-tyres.request.json -o output/verifier/tyres.json
python -m experiments.phase1.generated --gravity
python -m unittest discover -s tests -v
```

默认情况下 BrickNet 将碰撞网格下载到用户数据目录。若使用 Windows 的 `run-verifier.cmd`，请在项目根目录的 `.bricknet-env` 环境中安装依赖，并在下载网格前在 PowerShell 中设置 `$env:BRICKNET_DATA = "$PWD\.bricknet-data"`。使用其他环境时可直接运行以上 Python 命令。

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
