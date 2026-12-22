# 阶段三 · 水平直行滚动

带胎双轴轮架通过全部 13 项检查。沿用阶段二的 50 个生成模型，最终 48 个失败、2 个待复核。阶段三只评估具备可测试轮组的装配，不能据此推算生成模型的直行通过率。

## 在仓库根目录复测

```powershell
$env:PATH = "$PWD\.bricknet-env\Library\bin;$env:PATH"
$env:BRICKNET_DATA = "$PWD\.bricknet-data"
.\run-verifier.cmd tests\models\straight-roll.request.json -o output\verifier\phase3\roll.json
.\run-verifier.cmd tests\models\two-axles-tyres.ldr --wheels 4 --roll
& .\.bricknet-env\python.exe -B -m experiments.phase1.generated --roll
& .\.bricknet-env\python.exe -B -m unittest discover -s tests
```

v0.1 请求在 required 或 preferred 中加入 `"straight_roll": {}`。Python 调用 `verify(text, roll=True)`。请求只返回指定项目。若必须满足四轮与可靠防脱，应同时将 wheel_count 和 retention 列为必检。

批量结果在 output/phase3-50/reports/。results.csv 列出原因码、前进距离、最大横向偏移、最大偏航和最大滑移指标。编号目录包含模型、请求与逐轮报告。联调包解压后运行 `python check_contract.py 18/request.json 18/report.json` 可检查接口。

## 方法和边界

- 静置稳定性和接地都通过后，沿用原 PyBullet 场景，取水平面与首个轮轴垂直的方向，将绝对值最大的水平分量取正。只测这个方向，未识别语义车头。轮轴应平行，允许轴方向相反。无法拆出的内置轮组返回未知。
- 给机架一次 500 LDU/s 的水平初速度，关节电机关闭。观察 0.5 秒，不预设轮速。以机架质心相对起点的前向位移作为距离，逐步记录横向偏移、偏航和倾角峰值，检查非轮组刚体触地。
- 按静置时轴心离地高度估计有效半径，统一正反轴转向。将每步前进位移与轮轴角增量乘半径的差取绝对值累加，再除以前向累计路程与净弧长绝对值的较大者，上限为 1。该指标包括起步滑移，刚性共轴轮共用相同的轴角。它是直行筛查近似，不能还原每个轮胎的真实接触力或瞬时滑移率。
- 默认至少前进 80 LDU，峰值横移不超过 5 LDU、偏航不超过 5°、倾角不超过 5°，滑移指标不超过 0.2。配置位于 verifier/config.yaml。质量、摩擦和阈值均未实物标定，理想转轴假设继续保留在 assumed_retained_axes 中。

## 实验结果

| 模型 | 前进 LDU | 最大横移 LDU | 最大偏航 | 最大倾角 | 最大滑移指标 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 带胎双轴轮架 | 167.47 | 0.040 | 0.012° | 0.167° | 3.72% |
| 接口草案小车 | 116.36 | 0.001 | <0.001° | 0.135° | 3.56% |
| 生成样例 18 | 153.23 | 1.210 | 0.776° | 2.162° | 4.95% |

默认步长为 1/480 秒。将步长改为 1/960 和 1/1920 秒时三车判定仍通过。双轴轮架的距离分别变为 158.96 和 152.47 LDU，18 号的横移分别变为 0.052 和 0.107 LDU。接触求解对数值有影响。自动化测试还覆盖无摩擦滑行、距离不足、偏航、横移、倾角、缺少轮轴和前置检查失败。

50 个生成模型中，42 个初态穿插，2 个刚体关系未定，另 4 个静置或接地未通过，共 48 个跳过推行。01 号组合轮的内部轴不可见，返回未知。18 号完成推行且通过，但只有两个轮位，四轮要求仍失败。综合待复核的仍是 01 和 35。两辆额外对照车单独统计。
