# 验证器交接 · v0.1.0

仓库版本为 `v0.1.0`，文件接口的 `schema_version` 仍为字符串 `"0.1"`。验证器已完成独立转轴、静置、直行、外观四阶段实现及[第五阶段评估](experiments/phase5/README.md)。[主流程](pipeline/README.md) 已能直接调用此接口、读取报告和修复后重新验证。本文保留独立验证器的交接方式和 v0.1.0 原始对照数据。

## 选定模型后的高清展示

决策器已接入 [v0.2.0 的通用渲染器](renderer/README.md)，无需固定车型脚本和 `geo.npz`。运行任务时加 `--render`，达到交付目标后，每个入选版本单独调用一次 Blender。程序按请求和版本隔离输出目录，成功后读取 `perspective.png` 和 `model.blend`。展示失败时保留原验收结果。标准预览、六视图、失败重试及展示字段见[决策器出图说明](pipeline/rendering.md)。

## 先测报告读取

下载 [BrickNet-phase5-50.zip](https://github.com/ycc018/bricknet-extend/releases/download/v0.1.0/BrickNet-phase5-50.zip)，完整解压，打开 `index.html`。包内的 `check_contract.py` 只依赖 Python 3 标准库。在解压目录运行以下命令。

```powershell
python check_contract.py reports/01/request.json reports/01/report.json
python check_contract.py reports/02/request.json reports/02/report.json
```

| 入口 | 应得结果 | 检查重点 |
| --- | --- | --- |
| 01、35 | `INCOMPLETE` | 一体式轮组或轮件未归属，无法确认独立轴 |
| 02 | `FAILED` | 外观达标，底盘触地，部分车轮悬空 |
| 18 | `FAILED` | 直行通过，只有两个轮位，要求四个 |
| 仓库内 `straight-roll.request.json` | `ELIGIBLE` | 13 项必检全部通过，需按下节运行 |

联调包内 50 个生成样例共 48 个失败、2 个待复核。没有全部通过的生成样例。不要直接用失败比例估算验证器准确率。

## 再测实际调用

按[安装说明](README.md#快速复现)拉取子模块。在仓库根目录用 Python 3.12 的独立环境执行下列命令。机械验证仅需碰撞网格。先用真实正例跑通接受路径。

```powershell
python -m pip install ./BrickNet networkx pyyaml
python -m bricknet fetch-meshes
python -m verifier tests/models/straight-roll.request.json -o output/verifier/roll.json
python -m unittest discover -s tests
```

Windows 的 `run-verifier.cmd` 使用项目内 `.bricknet-env`，使用该脚本时请在下载网格前设置 `$env:BRICKNET_DATA = "$PWD\.bricknet-data"`。需要外观时另按[阶段四说明](experiments/phase4/README.md)准备 GLB 和本地 SigLIP 2 权重。

同一环境中可直接调用 Python 接口。不同环境可用 `subprocess.run` 调用验证器环境的 Python，传入上述命令行参数并设置 `check=True`。成功退出仅表示报告已生成。

```python
from verifier.contract import verify_request

report = verify_request("tests/models/straight-roll.request.json")
print(report["unsupported"])
for item in report["results"]:
    print(item["check"], item["status"], item["code"])
```

## 决策器验收顺序

1. 每次发起请求使用新的 `request_id`，修复同一个候选时保持 `candidate_id`、递增 `version`。模型路径相对请求文件，图片路径相对报告。进程失败时不要复用旧报告。
2. 核对版本和请求身份。确认每个请求项在 `results` 和 `unsupported` 中合计只出现一次。身份错误、漏项或重复项应作为接口错误处理。
3. 任何必检项为 `FAIL` 即失败。否则，有必检项为 `UNKNOWN`、`SKIPPED` 或不支持时保留待复核。所有必检项均为 `PASS` 才可接受。`preferred` 单独用于偏好比较。
4. 读取 `code` 和 `evidence` 定位故障，`reason` 供人阅读。零件编号从 0 开始，仅在当前版本有效。长度用 LDU，角度用度。缺少测量值时不要填零。

| 常见诊断 | 联调时关注的证据 |
| --- | --- |
| `STATIC_COLLISION`、`ROTATION_COLLISION` | 初始穿插与转动受阻分开处理，读取零件对、穿透深度和首个受阻角 |
| `WHEEL_COUNT_MISMATCH`、`SHALLOW_INSERTION` | 比较实际轮位和要求，或插入量与下限 |
| `JOINT_UNRESOLVED`、`PARTIAL_COVERAGE` | 检查每个目标的 `cause`、零件编号、型号和跳过原因 |
| `CHASSIS_GROUNDED`、`WHEEL_LIFTED`、`EXCESSIVE_TILT` | 读取底盘间隙、轮面编号、离地距离及倾角 |
| `ROLL_PREREQUISITE` | 先检查静置、接地和转轴条件 |

完整检查范围见[能力清单](verifier/能力清单.md)，字段和调用示例见[接口说明](verifier/README.md)。诊断码映射见 [contract.py](verifier/contract.py)，仿真和外观细分原因见 [gravity.py](verifier/gravity.py) 和 [visual.py](verifier/visual.py)。

当前模型针对简单独立轴。PyBullet 推行可以假定轮轴保持在位，卡扣实际保持力、复杂耦合和一体轮内部旋转仍需复核。外观分数尚无独立人工标签标定。请保留这些边界，避免在联调时把未知改判为通过。
