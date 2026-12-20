# BrickNet Extend · 可动乐高结构验证

给定一个没有运动标注的 LDraw 装配，判断哪些零件一起运动、车轴有没有被锁死、是否会滑出支撑，以及旋转时会撞到哪里。项目基于 [BrickNet](https://github.com/kulits/BrickNet)，当前重点是独立转轴的机械验证。

## 当前进度

| 阶段 | 状态 | 当前能力 |
| --- | --- | --- |
| 文字生成候选 | 本地已跑通 | BrickNet 生成序列、导出 LDraw、渲染预览 |
| 静态结构 | 已实现 | 解析平铺装配、恢复完整连接图、检查连通、重复放置、穿插和可选轮数 |
| 机械约束 | 已实现 | 先检查十字孔与轴的配合，再划分刚体，追踪锁死路径，区分车轮关节与附属铰链 |
| 单轴运动 | 已实现 | 直轴双向限位区间、360° 离散扫描、定位首次检测到碰撞的角度与零件 |
| 特殊连接 | 部分覆盖 | 卡扣、销和铰链的保持能力仍需标定，证据不足时返回 UNKNOWN |
| 整车与外观 | 尚未实现 | 重力稳定性、四轮接地、直行滚动和视觉语义验证 |

## 快速复现

在项目根目录运行。建议使用 Python 3.12 和独立环境。本地验证使用 BrickNet 0.1.1 的以下提交。仅运行验证器无需下载生成模型或使用 GPU。

```bash
git clone https://github.com/kulits/BrickNet.git BrickNet
git -C BrickNet checkout 23ddd7b1b8759d4c0b20b2a920beef4f8129f82d
python -m pip install ./BrickNet networkx pyyaml
python -m bricknet fetch-meshes
python -m verifier axis-review/round-round.ldr -o output/verifier/round-round.json
python -m verifier tests/models/two-axles.ldr --wheels 4
python -m unittest discover -s tests -v
```

如自定义 `BRICKNET_DATA`，下载网格和执行验证时使用同一目录。Windows 的 `run-verifier.cmd` 使用项目内已有的 `.bricknet-env` 和 `.bricknet-data`。使用其他环境时直接运行以上 Python 命令。

## 第一阶段实验

本地 17 项自动化测试通过，覆盖轮毂偏斜、附属铰链、部分缺失网格、组合轮件、整体旋转后的限位区间，以及两种支座模型各换 6 个生成树根节点再重建的检查。下表是手工对照实验，不能据此估计未知模型上的准确率。

| 输入 | 结果 | 关键证据 |
| --- | --- | --- |
| [双圆孔](axis-review/round-round.ldr) | PASS | 两个刚体、一个旋转关节，181 个姿态通过 |
| [十字孔](axis-review/round-cross.ldr) | FAIL | 静态无穿插，固定路径 1 → 0 → 2 → 3 锁轴 |
| [单侧缺轴套](tests/models/missing-bush.ldr) | FAIL | 负方向先失去支撑 |
| [短底板](tests/models/arm-clear.ldr) | PASS | 转臂可以扫完整圈 |
| [长底板](tests/models/arm-blocked.ldr) | FAIL | 96° 通过，98° 首次检测到转臂 5 与底板 0 干涉 |
| [双轴四轮架](tests/models/two-axles.ldr) | PASS | 两根独立车轴，每根带两个轮毂 |

另一次本地摸底中，16 个生成候选有 15 个导出成功。要求四轮时，13 个检测到超容差的静态穿插，另 2 个证据不足。这个小批次未做独立人工标注。默认穿透容差 1 LDU、角度步长 2°、轴向步长 2 LDU，均为实验初值。离散扫描可能遗漏采样点之间的干涉，PASS 只覆盖当前阶段。

## 代码与报告

- [验证器说明](verifier/README.md) 和 [参数配置](verifier/config.yaml) 介绍运行方式、状态和适用边界。
- [几何与拓扑](verifier/topology.py)、[约束推断](verifier/constraints.py)、[运动扫描](verifier/motion.py) 分别输出可核对的证据。
- [测试代码](tests/test_verifier.py) 和 [单轴对照记录](axis-review/README.md) 可用于复核结论。
- [生成脚本](run-bricknet.cmd) 需要另行准备上游源码、生成权重和渲染环境。仓库不包含本地虚拟环境、模型、网格和运行输出。

报告中 `FAIL` 表示明确失败，`UNKNOWN` 表示证据不足，`SKIPPED` 表示前提不满足而跳过。只有必检项全部通过才返回 `PASS`。零件编号从 0 开始，按当前模型的零件行顺序排列。
