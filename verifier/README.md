# 第一阶段 · 独立转轴验证器

输入一个平铺的 LDraw 装配，检查放置、连通、固定路径、同轴支撑、整圈旋转净空和直轴双向限位。结论只覆盖这些项目。重力、接地、直行和视觉不在本阶段内。

## 运行

在项目根目录打开 PowerShell。双击 `run-verifier.cmd` 会检查双圆孔样例并保存报告。检查其他模型可用以下命令。

```powershell
.\run-verifier.cmd axis-review\round-cross.ldr -o output\verifier\round-cross.json
.\run-verifier.cmd tests\models\arm-blocked.ldr -o output\verifier\arm-blocked.json
.\run-verifier.cmd tests\models\two-axles.ldr --wheels 4 -o output\verifier\two-axles.json
.\run-verifier.cmd tests\models\wheel-clip.ldr --wheels 1 -o output\verifier\wheel-clip.json
.\run-verifier.cmd output\bricknet\run-19008-6856\candidates-19008\3.ldr --wheels 4 -o output\verifier\candidates-19008\3.json
```

省略 `-o` 时标准输出为 JSON。命令成功完成表示已生成报告，模型结论读取 `status`。默认不限制轮数。启动脚本使用本地 `.bricknet-env` 的 BrickNet、NetworkX、NumPy、SciPy、PyBullet、PyYAML 和 `.bricknet-data/cvx` 网格。无需启动生成模型。

在相同环境里也可以直接调用 Python。

```python
from pathlib import Path
from verifier import verify

text = Path("tests/models/two-axles.ldr").read_text(encoding="utf-8-sig")
report = verify(text, required_wheels=4)
print(report["status"], report["checks"])
```

## 对照实验

| 模型 | 当前默认参数下的预期 |
| --- | --- |
| [双圆孔](../axis-review/round-round.ldr) | PASS，两个刚体、两处支撑合成一个转轴，两侧都有阻挡 |
| [十字孔](../axis-review/round-cross.ldr) | FAIL，固定路径 1 → 0 → 2 → 3，跳过该轴的运动扫描 |
| [去掉一个轴套](../tests/models/missing-bush.ldr) | FAIL，沿轴线负方向先丢失支撑，整圈旋转仍无干涉 |
| [转臂与短底板](../tests/models/arm-clear.ldr) | PASS，转臂扫过 360° |
| [转臂与长底板](../tests/models/arm-blocked.ldr) | FAIL，初始无碰撞，96° 通过，98° 首次检测到零件 5 与 0 穿插 |
| [双轴四轮架](../tests/models/two-axles.ldr) | PASS，两个独立转轴，每轴两个刚性安装的轮毂 |

以上是手工构造的几何对照。另有一个从生成候选中截取的[卡扣轮位](../tests/models/wheel-clip.ldr)，可以直接运行。完整生成模型和报告位于本地 `output/`，上面的 3 号车命令需要本地已有对应候选。

## 读报告

- 所有索引从 0 开始。`parts[i]` 是第 i 个零件实例对应的型号，按 LDraw 的 1 型行计数。`connections` 保存连接双方、连接器索引、子类型及分类。`bodies` 是固定边的连通分量。
- `checks` 汇总解析、连通性、重复放置、静态穿插、轮数、十字配合和机构检查。静态检查覆盖所有有网格的零件对。缺少网格时仍保留已检测到的静态或旋转碰撞，未检测到碰撞时对应检查为 `UNKNOWN`。
- `checks.fixed_fit.invalid_edges` 指向配合超差的连接。合并刚体前检查十字孔与轴的夹角、横向偏移和绕轴扭转偏差。扭转取距最近 90° 整数倍的差值，沿用轴线角度容差。超差的连接不参与合并，报告 `CROSS_MISALIGNED`。
- `checks.fixed_fit.shallow_edges` 列出浅插连接。将轴的有限线段投影到孔轴上，和孔的有效段求交，得到 `engagement_ldu`，再除以孔长得到 `engagement_ratio`。默认要求至少 4 LDU 且达到孔长的 50%。低于任一实验下限时标为 `UNKNOWN / CROSS_SHALLOW`，不合并该连接，跳过依赖这项配合的转轴扫描。其他独立轴继续检查。
- `checks.static_collision.collisions` 同时提供零件型号、是否重复、是否属于同一刚体、直接连接索引和种类、超出容差的深度。连接列表为空表示没有检测到直接连接。已有固定连接的零件对仍参与碰撞判断。
- 检出独立轮件、含轮组合件或要求正数个车轮时，`checks.mechanism.scope` 为 `wheels`。直接连接轮件或通过十字轴安装轮件的关节标为 `target: true`，其余关节只作诊断。附属件仍参与整机静态检查和车轮旋转碰撞检查。其余模型的范围为 `all`，所有关节参与汇总。
- `joints` 每项列出刚体和支撑边索引。`constraint_status` 只判断固定路径与轴线约束。`fixed_path` 以零件实例编号记录锁死路径。`moving` 是被移动的一组零件，其余零件保持初始位姿。两个同轴支撑若属于同一对刚体，合并为一个关节。
- `rotation` 在 0° 即超出运动穿透容差时报告 `INITIAL_INTERFERENCE`，跳过轴向扫描。初态合格后，在转动途中首次超限才报告 `ROTATION_BLOCKED`，保留最后通过角、首次受阻角、穿透深度及碰撞双方。
- `axial` 分别沿报告中的轴方向和反方向平移，在首次检测到超限的采样区间内二分至宽度不超过 0.01 LDU。`last_clear_ldu` 为最后未超限位置，`stop_at_ldu` 为已超限位置。若后者仍与失去支撑的位置重合，限位记为未知。
- 对每侧形成限位的零件对单独回查，按数值余量定位首次可测穿透，得到 `contact_interval_ldu`。两侧限位均通过时，将两个接触区间相加得 `play_interval_ldu`，取中点作游隙估计 `axial_play_ldu`。该估计涉及网格近似和离散采样。整个区间高于复核阈值时报告 `EXCESSIVE_AXIAL_PLAY`，跨越阈值时报告 `AXIAL_PLAY_AT_LIMIT`，两者均为 `UNKNOWN`。
- `PASS` 表示所检查项目通过，`FAIL` 表示有明确失败，`UNKNOWN` 表示证据不足，`SKIPPED` 表示前置条件不成立。明确失败优先，其余情况必须全部通过才能得到 PASS。某一关节锁死后仍会检查其他独立关节。

## 参数与边界

用 `--config 文件路径` 覆盖 [config.yaml](config.yaml) 中的指定项。未指定的项沿用项目配置，未知参数名会报错，每次报告保留实际配置。长度单位为 LDU，角度单位为度。默认静态和运动穿透容差均为 1 LDU，比较穿透深度时另留 0.0001 LDU 的数值余量以减少位姿舍入影响。同轴误差上限为 1°、0.5 LDU。每 2° 扫一次旋转，每 2 LDU 采一次轴向位移。离散采样可能漏掉窄区间干涉。

十字轴下限由 `min_cross_engagement_ldu` 和 `min_cross_engagement_ratio` 控制，游隙复核阈值 `max_axial_play_ldu` 默认为 5 LDU。三项都是筛查初值，尚未做实物标定。可用双轴四轮架复测，将零件 5 的 Z 坐标从 31 改成 38 时，总游隙从约 2 增至约 9 LDU。改成 58.5 时仅剩 5% 的孔长与轴重叠，此时不再假定轮毂能带动车轴。

凸点、固定连接和轴与十字孔的配合按刚性处理。圆孔与十字轴、圆孔与销、铰链作为潜在转轴。仅直轴与圆孔执行刚性限位检查。卡扣、销和铰链的保持能力、耦合关节、缺失网格不会据此判为通过。未知接口旁的候选轴即使旋转净空通过，也不证明能自由转动或不会脱落。

轮数按零件目录名称估计。带胎轮件如 `3464c01` 计一个轮位，轮胎、轮盖、方向盘、轮架不另计。无法拆分的含轮组合件如 `122c02` 列入 `wheel_count.unresolved`。只处理平铺的刚性零件装配，不展开 MPD 子模型，不验证真实装配强度、弹性和动力学。

## 卡扣轮位的轴向检查

`checks.clip_fit.edges` 列出本次检查的连接索引。只处理轮毂与轮架间已识别的 `clip/bar` 配对，要求两端有同向的 3 型接口，接口位于对应线段端点，轴线在容差内且卡扣段不长于轮销段。没有适用配对时不输出该项。即使错位使铰链边消失，只要卡扣边仍在，就能用零件目录中的接口定位。

在 `connections[i].clip_fit` 中，`overlap_ldu` 是轴向重叠长度。内、外侧余量 `inner_margin_ldu`、`outer_margin_ldu` 为负表示伸出对应端。最大伸出量超过 `clip_overhang_tolerance_ldu` 时返回 `FAIL / CLIP_NOT_SEATED`。默认 0.5 LDU 是实验初值。缺网格时仍检查套入量。

套入检查通过后，`pull` 按 `axial_step_ldu` 沿轮销向外移动轮毂，直到连接器线段失去重叠。只测轮毂和轮架这对零件，避免把车身或轮胎碰撞计入卡扣。记录初态穿透、峰值和增量 `rise_ldu`。轮毂或轮架缺网格时该测量为 `UNKNOWN`。穿透增量的单位是 LDU，无法据此换算拔出力。正常轮位的 `clip_fit` 可以通过，关节的 `axial` 仍为 `UNKNOWN / CLIP_RETENTION_UNVERIFIED`。

以样例为例，保持轮架不动，将轮毂和轮胎的 X 坐标同步修改即可复测。

| X 坐标（LDU） | 套入长度（LDU） | 外侧余量（LDU） | 安装检查 | 总结论 |
| --- | --- | --- | --- | --- |
| 30 | 10 | 1 | PASS | UNKNOWN |
| 32 | 9 | −1 | FAIL | FAIL |
| 34 | 7 | −3 | FAIL，铰链边已消失 | FAIL |

## 回归测试

```powershell
$env:PATH = "$PWD\.bricknet-env\Library\bin;$env:PATH"
$env:BRICKNET_DATA = "$PWD\.bricknet-data"
& .\.bricknet-env\python.exe -B -m unittest discover -s tests -v
```

测试包含双圆孔和十字孔各 6 种生成树根节点的序列化与重建。这 12 次复核用于检验结论是否受编码影响，仍然只有两种原始结构。
