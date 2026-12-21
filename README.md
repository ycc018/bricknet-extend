# BrickNet Extend · 可动乐高结构验证

给定一个没有运动标注的 LDraw 装配，判断哪些零件一起运动、车轴有没有被锁死、是否会滑出支撑，以及旋转时会撞到哪里。项目基于 [BrickNet](https://github.com/kulits/BrickNet)，当前重点是独立转轴的机械验证。

## 当前进度

**四轮车决策器已经接入。** Windows 双击 [run-decision.cmd](run-decision.cmd) 复现卡丁车的两条修复路线，输出原车和改装版的离线三维对照。使用其他输入、查看复验依据或对接验证器，见[决策器使用指南](decision/run.md)。

| 阶段 | 状态 | 当前能力 |
| --- | --- | --- |
| 文字生成候选 | 本地已跑通 | BrickNet 生成序列、导出 LDraw、渲染预览 |
| 静态结构 | 已实现 | 解析平铺装配、恢复完整连接图、检查连通、重复放置、穿插和可选轮数 |
| 机械约束 | 已实现 | 检查十字轴的对齐与插入量，划分刚体，追踪锁死路径，区分车轮关节与附属铰链 |
| 单轴运动 | 已实现 | 测量双向限位和轴向游隙，扫描 360°，区分初始穿插和转动途中受阻 |
| 特殊连接 | 部分覆盖 | 检查 3 型轮销卡扣的套入量，记录向外拔出时的穿透变化。实际保持能力仍需标定 |
| 整车与外观 | 尚未实现 | 重力稳定性、四轮接地、直行滚动和视觉语义验证 |
| 候选决策 | 可运行 | 阶段一筛选、局部试装、回滚、补采样、综合报告接入和停止条件。整车合格依赖外部 v0.2 报告 |

## 项目结构

| 目录 | 用途 | 当前状态 |
| --- | --- | --- |
| [requirements_parser/](requirements_parser/) | 解析自然语言中的必检条件和外观偏好 | 预留 |
| [BrickNet/](https://github.com/kulits/BrickNet/tree/23ddd7b1b8759d4c0b20b2a920beef4f8129f82d) | 生成候选并导出 LDraw | 上游 Git 子模块 |
| [candidate_pool/](candidate_pool/) | 带颜色的装配去重、候选编号、版本与请求管理 | 可运行 |
| [verifier/](verifier/) | 独立检查装配，输出逐项结论和故障位置 | 第一阶段可运行 |
| [decision/](decision/) | 根据验证结果、历史和预算选择下一步 | 可运行 |
| [repair/](repair/) | 多路线局部试装与比较 | 可运行 |
| [pipeline/](pipeline/) | 调度候选切换、补采样、修复和复验 | 可运行 |
| [tests/](tests/) 和 [axis-review/](axis-review/) | 自动化测试、手工对照模型和实验记录 | 可运行 |
| [.bricknet-data/](.bricknet-data/) | Windows 脚本使用的碰撞网格 `cvx/`、渲染资源 `glb/`、生成权重 `models/` | 仅目录 |
| [output/](output/) | 生成文件写入 `bricknet/`，验证报告可写入 `verifier/` | 仅目录 |

决策器使用固定四轮车模板。原始描述仅传给生成器及验证请求，暂不从文本推断必检项。

## 快速复现

首次克隆时一并拉取上游 BrickNet。已有本仓库的用户可在根目录执行 `git submodule update --init --recursive`。子模块固定在本地验证过的 BrickNet 0.1.1 提交 `23ddd7b`。

```bash
git clone --recurse-submodules https://github.com/ycc018/bricknet-extend.git
cd bricknet-extend
```

在项目根目录运行以下命令。建议使用 Python 3.12 和独立环境。仅运行验证器无需下载生成模型或使用 GPU。

```bash
python -m pip install ./BrickNet networkx pyyaml
python -m bricknet fetch-meshes
python -m verifier axis-review/round-round.ldr -o output/verifier/round-round.json
python -m verifier tests/models/two-axles.ldr --wheels 4
python -m decision run tests/models/n10-12101-0.path --compare
python -m unittest discover -s tests -v
```

默认情况下 BrickNet 将碰撞网格下载到用户数据目录。若使用 Windows 的 `run-verifier.cmd`，请在项目根目录的 `.bricknet-env` 环境中安装依赖，并在下载网格前在 PowerShell 中设置 `$env:BRICKNET_DATA = "$PWD\.bricknet-data"`。使用其他环境时可直接运行以上 Python 命令。

## 第一阶段实验

本地 26 项自动化测试覆盖十字轴浅插、游隙与临界值、初始干涉、卡扣套入与拔出方向、轮毂偏斜、附属铰链、部分缺失网格、组合轮件、整体旋转后的限位区间，以及两种支座模型各换 6 个生成树根节点再重建的检查。下表是几何对照实验，不能据此估计未知模型上的准确率。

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

另一次本地摸底中，16 个生成候选有 15 个导出成功。要求四轮时，13 个检测到超容差的静态穿插，另 2 个证据不足。这个小批次未做独立人工标注。默认穿透容差 1 LDU、角度步长 2°、轴向步长 2 LDU，均为实验初值。离散扫描可能遗漏采样点之间的干涉，PASS 只覆盖当前阶段。

## 代码与报告

- [验证器说明](verifier/README.md) 和 [参数配置](verifier/config.yaml) 介绍运行方式、状态和适用边界。
- [几何与拓扑](verifier/topology.py)、[约束推断](verifier/constraints.py)、[运动扫描](verifier/motion.py) 分别输出可核对的证据。
- [测试代码](tests/test_verifier.py) 和 [单轴对照记录](axis-review/README.md) 可用于复核结论。
- [生成脚本](run-bricknet.cmd) 使用上游子模块，需要另行准备生成权重和渲染环境。仓库不包含本地虚拟环境、模型权重、网格和运行输出。

报告中 `FAIL` 表示明确失败，`UNKNOWN` 表示证据不足，`SKIPPED` 表示前提不满足而跳过。只有必检项全部通过才返回 `PASS`。零件编号从 0 开始，按当前模型的零件行顺序排列。
