# 独立转轴、整车与外观验证器

要从一句描述或一组候选跑到最终判定，请使用 [pipeline 自动流程](../pipeline/README.md)。本文介绍验证器的独立用法。

输入一个平铺的 LDraw 装配，检查放置、连通、固定路径、同轴支撑、整圈旋转净空和直轴双向限位。阶段二可追加静置稳定性、车轮接地及底盘间隙检查。阶段三支持水平直行滚动，阶段四支持多视角车身主色与图文匹配。

批量复测使用[固定的 50 个生成样例](../experiments/phase1/generated50/README.md)。在仓库根目录运行 `python -m experiments.phase1.generated` 检查阶段一，加 `--gravity` 同时检查阶段二。

## 与决策器交换 v0.1 报告

在仓库根目录执行下方命令。[请求示例](../tests/models/arm-blocked.request.json)引用同目录下的转臂模型，运行时按请求文件所在目录解析 `model_path`。

```powershell
.\run-verifier.cmd tests\models\arm-blocked.request.json -o output\verifier\report.json
```

也可以直接调用 [Python 接口](contract.py)。

```python
from verifier.contract import verify_request

report = verify_request("tests/models/arm-blocked.request.json")
print(report["results"], report["unsupported"])
```

请求中的 `required` 至少包含一个检查项，`preferred` 可以省略，两者不能重名。轮数由 `wheel_count.expected` 指定，不能同时传 `--wheels`。可选的 `prompt` 不改变检查范围。请求格式无效或模型文件读取失败时，命令以非零状态退出，调用方应拒收本次结果。

报告原样回传 `schema_version`、`request_id`、`candidate_id`、`version`。随后是 `results` 和 `unsupported` 两个数组。只输出请求的检查项，每项恰好出现一次。每条结果含 `check`、`status`、`code`、`reason`、`evidence`。决策器核对身份和必检范围后自行判定是否接受候选。

| 检查编号 | 结论和证据 |
| --- | --- |
| `parse`、`connectivity`、`duplicate` | 零件数、错误行号、连通组件、重复零件对 |
| `static_collision`、`wheel_count` | 初始穿透双方、类别、实测深度、适用阈值、缺失网格、要求与已识别轮位 |
| `alignment`、`mount` | 同轴偏差、十字孔及圆孔插入量和比例、卡扣套入及余量 |
| `rotation` | 仅判断是否存在固定路径锁死，失败时保留 `locked_path` |
| `retention` | 双向支撑与限位、游隙区间、轮销拔出路径。卡扣、销和轮毂自带圆柱轴的实际保持力未确认时为 `UNKNOWN` |
| `sweep` | 采样净空、碰撞双方、最后通过角与首次超限角。只支持 `range_deg: 360` |
| `stability` | 静置时间、速度、倾角、估计重心、支撑多边形以及重心投影距支撑边界的余量 |
| `ground_contact` | 各轮最低点、悬空距离、非轮件最小间隙及对应零件编号 |
| `straight_roll` | 水平推行距离、横移、偏航、倾角、各轴转角及滑移 |
| `body_color` | 要求色、可见车身主色、各色像素数、参与判色的材质与零件编号、各视角证据 |
| `appearance` | 外观描述、图文模型、各视角匹配分、均值、最值及可选阈值 |

`sweep.target` 选 `wheel_groups` 时只汇总轮组的扫描结果，选 `independent_axes` 时检查所有识别到的独立轴，包括附属铰链。不能可靠识别目标时返回 `UNKNOWN`。非整圈范围和未接入的检查编号列入 `unsupported`。

各目标按当前模型内的 `axis_0` 等编号区分。`part_ids` 从 0 开始，按平铺零件记录计数。长度用 LDU，角度用度，未知测量值省略。一个明确失败即可使该项为 `FAIL`，其余目标的证据仍保留。全部通过才是 `PASS`，全部因前置条件不足而跳过才是 `SKIPPED`，部分通过、部分跳过时为 `UNKNOWN`。

轮组证据中的 `module` 区分单轮轴 `single_axle`、刚性共轴轮组 `shared_axle`、卡扣轮 `wheel_clip`、铰接轮 `wheel_hinge`、轮毂自带圆柱轴 `wheel_journal` 和同杆双轮 `wheelset`。用 `wheel_ids`、`shaft_ids`、`support_ids` 和 `tyre_ids` 定位零件。内置在轮毂内的轴没有单独的零件编号。必检要求正数个轮位却没有识别到轮件时，附属关节不能替代轮组通过检查。轮数仅为偏好时不改变必检范围。

阶段五在轮组无法判定时补充了可选的 `evidence[].cause`。请先读单项的 `status` 和 `code`，再看每个目标的原因。已有请求和判定规则保持不变。

| `cause` | 证据含义 | 示例 |
| --- | --- | --- |
| `NO_WHEEL_TARGET` | 要求检查轮组，未找到目标，`part_ids` 为空 | 15、28 |
| `INTEGRATED_WHEELS` | 识别到一体式轮组，当前网格无法分离内部转轴 | 01 的零件 1、6 |
| `UNASSIGNED_WHEELS` | 识别到轮件，未能将其归入独立关节 | 35 的零件 5、7、11、13 |

后两类同时给出对应的 `models`。一个模型可能同时有已识别的转轴和未归属的轮件，例如 37。各项结论的统计口径见[第五阶段评估](../experiments/phase5/README.md)。

上述转臂样例的 `sweep` 返回 `FAIL / ROTATION_COLLISION`。零件 5 和 0 在 96° 尚未超限，98° 首次超限，穿透约 1.324 LDU。该转臂无法识别车身，偏好 `body_color` 返回 `UNKNOWN`。如需查看完整连接图和内部阈值，可用同一份模型直接运行下方原始报告命令。

## 阶段四外观验证

见[完整请求](../tests/models/visual.request.json)和[资源准备、复测与限制](../experiments/phase4/README.md)。两项均可单独放在 `required` 或 `preferred`。以下示例要求红色，把整体外观列为偏好。

```json
{
  "required": {"body_color": {"value": "red"}},
  "preferred": {"appearance": {"description": "A small red toy vehicle with four large black tires.", "min_score": 0.5}}
}
```

- `body_color.value` 填 LDraw 英文颜色名，也支持红色、黄色、蓝色、绿色、黑色、白色、灰色和橙色。常用基础色按色系归并，指定细分色时按具体颜色比较。识别不到车身、遮挡严重、混色无明显主色或视角冲突时返回 `UNKNOWN`。
- 只有请求 `appearance` 时才使用文字。优先使用 `appearance.description`，省略时使用 `prompt`。描述和模型权重缺失、描述超过 64 个词元或视角判定冲突时保留 `UNKNOWN`。省略 `min_score` 时返回 `UNKNOWN / SCORE_ONLY` 和可供比较的分数。阈值范围为 (0, 1]，所有视角均达标才通过，所有视角均低于阈值才失败。
- JSON 请求加 `-o` 后，图片路径相对于报告目录。Python 入口可以传 `verify_request(path, views_dir=Path("output/views"))`，将报告放在该目录的上一级。省略保存目录时仍返回各视角的测量数据。两项共享一次渲染。直接输入 LDraw 不启用外观检查。

## 阶段三直行滚动

实际执行推行时，`straight_roll.evidence[0].trajectory` 随同判定保存。每个 `groups` 项给出刚体零件编号和初始中心 `origin`。每个 `frames` 项含时间 `t`（秒）与按刚体顺序排列的 `poses`，每个位姿为 `[x, y, z, qx, qy, qz, qw]`，位置使用 LDU。记录初始帧、抽样帧和结束帧，最多 61 帧。回放与运动判定使用同一次仿真。跳过的检查或早期报告可能没有轨迹。

请求 `"straight_roll": {}`，或用 `--roll`、`verify(text, roll=True)`。在静置场景中只施加一次水平初速度，检查净位移、轮轴转角、累计滑移、最大横移、偏航和动态稳定性。未通过前置检查时跳过，组合轮内部轴不可见时返回未知。详见[运行示例与判定阈值](../experiments/phase3/README.md)。

## 阶段二的调用与解释

可在 `required` 或 `preferred` 中独立请求 `"stability": {}`、`"ground_contact": {}`。两项共享一次仿真。接口只返回请求过的项目。直接验证 LDraw 时加 `--gravity`，Python 入口用 `verify(text, required_wheels=4, gravity=True)`。配置见 [config.yaml](config.yaml)，默认不启动静置仿真。

```powershell
.\run-verifier.cmd tests\models\two-axles-tyres.request.json -o output\verifier\phase2\two-axles-tyres.report.json
.\run-verifier.cmd tests\models\two-axles.ldr --wheels 4 --gravity -o output\verifier\phase2\two-axles.raw.json
```

- [带胎轮架](../tests/models/two-axles-tyres.request.json)的机架与两根可自由转动的轴组成 3 个刚体，地面支撑来自零件 11 至 14。底板 0 离地约 9 LDU。原始裸轮架底板与轮毂齐平，`stability` 通过，`ground_contact` 返回 `CHASSIS_GROUNDED`。
- 使用输入姿态作为直立基准，LDraw 的 +Y 朝下，静止后最低几何点对齐地面 Y=0。各刚体按碰撞凸包体积和相同密度估算质量。关节保留绕轴自由度，忽略轴向游隙，未确定保持力的关节列入 `assumed_retained_axes`。整件组合轮用 `rigid_composite_ids` 标明。上述假设不会让原来未知的防脱和内部转动检查通过。
- `stability` 报告中的 `elapsed_s` 是仿真时长，`speed_ldu_s` 和 `angular_speed_deg_s` 是各刚体最终速度的最大值。`tilt_deg` 是机架竖直方向相对初态的偏角。`part_ids` 列出支撑零件，`support_polygon_xz_ldu` 为接触点的水平投影凸包。`support_margin_ldu` 为估计重心投影相对各边的最小内侧余量。边界附近或退化支撑为未知。
- `ground_contact` 的 `wheel_id` 表示轮件，`surface_id` 表示实际测量的轮胎或裸轮毂，`gap_ldu` 表示离地高度。非轮件用 `clearance_ldu` 标出最小间隙。按所有可识别轮位判断接地，需要四轮时应另请求 `wheel_count`。没有轮位、缺少底盘或双轮组合件没有可区分的轮面时保留未知。
- 结构已明确失败时跳过仿真。未能可靠划分机架和独立轴，或缺少网格时返回未知。仿真超时返回 `SETTLE_TIMEOUT`，跳过接地检查。模型已静止但倾斜超限时仍给出实际接地情况。详见[验收、阈值及限制](../experiments/phase2/README.md)。

## 直接验证 LDraw 并查看原始报告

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

## 读原始报告

- 所有索引从 0 开始。`parts[i]` 是第 i 个零件实例对应的型号，按 LDraw 的 1 型行计数。`connections` 保存连接双方、连接器索引、子类型及分类。`bodies` 是固定边的连通分量。
- `checks` 汇总解析、连通性、重复放置、静态穿插、轮数、十字配合和机构检查。静态检查覆盖所有有网格的零件对。缺少网格时仍保留已检测到的静态或旋转碰撞，未检测到碰撞时对应检查为 `UNKNOWN`。
- `checks.fixed_fit.invalid_edges` 指向配合超差的连接。合并刚体前检查十字孔与轴的夹角、横向偏移和绕轴扭转偏差。扭转取距最近 90° 整数倍的差值，沿用轴线角度容差。超差的连接不参与合并，报告 `CROSS_MISALIGNED`。
- `checks.fixed_fit.shallow_edges` 列出浅插连接。将轴的有限线段投影到孔轴上，和孔的有效段求交，得到 `engagement_ldu`，再除以孔长得到 `engagement_ratio`。默认要求至少 4 LDU 且达到孔长的 50%。低于任一实验下限时标为 `UNKNOWN / CROSS_SHALLOW`，不合并该连接，跳过依赖这项配合的转轴扫描。其他独立轴继续检查。
- `checks.static_collision.collisions` 提供零件型号、重复状态、刚体关系、直接连接索引、类别、穿透深度、容差和超出量。已有固定连接的零件对仍参与碰撞判断。`fit_overlaps` 保留超过普通阈值但在配合阈值内的零件对，对应接口证据 `WITHIN_FIT_TOLERANCE`。
- `checks.bearing_fit.edges` 指向轮毂圆孔与轴、销或自带圆柱轴与轴套的连接。比较投影重叠与较短有效段长度，完整套入可通过几何安装检查，部分套入为 `UNKNOWN / PARTIAL_BEARING_FIT`。同轴误差超限为 `FAIL`。
- 检出独立轮件、含轮组合件或要求正数个车轮时，`checks.mechanism.scope` 为 `wheels`。直接连接轮件或通过十字轴安装轮件的关节标为 `target: true`，其余关节只作诊断。附属件仍参与整机静态检查和车轮旋转碰撞检查。其余模型的范围为 `all`，所有关节参与汇总。
- `joints` 每项列出刚体和支撑边索引。`constraint_status` 只判断固定路径与轴线约束。`fixed_path` 以零件实例编号记录锁死路径。`moving` 是被移动的一组零件，其余零件保持初始位姿。两个同轴支撑若属于同一对刚体，合并为一个关节。
- `rotation` 在 0° 即超出运动穿透容差时报告 `INITIAL_INTERFERENCE`，跳过轴向扫描。初态合格后，在转动途中首次超限才报告 `ROTATION_BLOCKED`，保留最后通过角、首次受阻角、穿透深度及碰撞双方。
- `axial` 分别沿报告中的轴方向和反方向平移，在首次检测到超限的采样区间内二分至宽度不超过 0.01 LDU。`last_clear_ldu` 为最后未超限位置，`stop_at_ldu` 为已超限位置。若后者仍与失去支撑的位置重合，限位记为未知。
- 对每侧形成限位的零件对单独回查，按数值余量定位首次可测穿透，得到 `contact_interval_ldu`。两侧限位均通过时，将两个接触区间相加得 `play_interval_ldu`，取中点作游隙估计 `axial_play_ldu`。该估计涉及网格近似和离散采样。整个区间高于复核阈值时报告 `EXCESSIVE_AXIAL_PLAY`，跨越阈值时报告 `AXIAL_PLAY_AT_LIMIT`，两者均为 `UNKNOWN`。
- `PASS` 表示所检查项目通过，`FAIL` 表示有明确失败，`UNKNOWN` 表示证据不足，`SKIPPED` 表示前置条件不成立。明确失败优先，其余情况必须全部通过才能得到 PASS。某一关节锁死后仍会检查其他独立关节。

## 参数与边界

用 `--config 文件路径` 覆盖 [config.yaml](config.yaml) 中的指定项。未知参数名会报错，原始报告保留实际配置。普通静态穿插 `static_tolerance_ldu` 为 0.5 LDU。直接固定连接、轮毂与轮胎、轴孔、轮销和铰链配合用 `fit_tolerance_ldu`，默认 1 LDU。重复放置和已作废的连接按普通阈值检查。运动容差为 1 LDU。同轴误差上限为 1°、0.5 LDU。角度和长度分别留 0.0001° 和 0.0001 LDU 的舍入余量。每 2° 扫一次旋转，每 2 LDU 采一次轴向位移。离散采样可能漏掉窄区间干涉。

十字轴下限由 `min_cross_engagement_ldu` 和 `min_cross_engagement_ratio` 控制，游隙复核阈值 `max_axial_play_ldu` 默认为 5 LDU。三项都是筛查初值，尚未做实物标定。可用双轴四轮架复测，将零件 5 的 Z 坐标从 31 改成 38 时，总游隙从约 2 增至约 9 LDU。改成 58.5 时仅剩 5% 的孔长与轴重叠，此时不再假定轮毂能带动车轴。

凸点、固定连接和通过配合检查的十字轴按刚性处理。圆孔与十字轴、圆孔与销、铰链、轮毂自带圆柱轴与支座轴套作为潜在转轴。直轴可按刚性限位判定。销和自带圆柱轴保留双向几何证据，开放方向分别标为 `PIN_OPEN_PATH` 和 `JOURNAL_OPEN_PATH`，总防脱结论仍为未知。普通把手的 `clip/bar` 连接不足以确认轮轴。

轮数按零件和接口计数。带胎轮件如 `3464c01` 计一个轮位，轮胎、轮盖、方向盘和空轮架不另计。Technic 带轮仅在与专用轮胎直接配合时计数。`2496` 和已核对双轮位的组合件（如 `122c02`）各计两位。组合件内部的轴、安装和旋转仍待复核。数量不明的组合件如 `3137c02` 列入 `wheel_count.unresolved`。额外轮件和重复轮件都参与计数，重复放置另检。只处理平铺装配，不展开 MPD 子模型，不验证真实强度、弹性和动力学。

## 卡扣轮位的轴向检查

`checks.clip_fit.edges` 列出本次检查的连接索引。只处理轮毂与轮架间已识别的 `clip/bar` 配对，要求两端有同向的 3 型接口，接口位于对应线段端点，轴线在容差内且卡扣段不长于轮销段。没有适用配对时不输出该项。即使错位使铰链边消失，只要卡扣边仍在，就能用零件目录中的接口定位。

在 `connections[i].clip_fit` 中，`overlap_ldu` 是轴向重叠长度。内、外侧余量 `inner_margin_ldu`、`outer_margin_ldu` 为负表示伸出对应端。最大伸出量超过 `clip_overhang_tolerance_ldu` 时返回 `FAIL / CLIP_NOT_SEATED`。默认 0.5 LDU 是实验初值。缺网格时仍检查套入量。

套入检查通过后，`pull` 沿轮销向外移动轮毂，步长取 `axial_step_ldu` 和 0.25 LDU 中较小者，直到连接器线段失去重叠。只测轮毂和轮架，记录初态、峰值、增量 `rise_ldu` 以及首次超过初态的采样区间。观察结果为 `DEPTH_RISE` 或 `NO_DEPTH_RISE`，缺网格时为 `UNKNOWN`。穿透增量的单位是 LDU，无法据此换算拔出力。正常轮位的 `clip_fit` 可以通过，关节的 `axial` 仍为 `UNKNOWN / CLIP_RETENTION_UNVERIFIED`。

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
