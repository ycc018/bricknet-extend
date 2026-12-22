# 四轮车需求与外观偏好

[preferences](./__init__.py) 为主流程构造可选的外观检查，固定的 13 项机械和结构必检由 [decision/contract.py](../decision/contract.py) 维护。

| 输入 | 自动选择的外观偏好 |
| --- | --- |
| `A small blue go-kart with black tires` | 车身蓝色和图文匹配 |
| `一辆红色小车` | 车身红色和图文匹配 |
| `A car with red wheels` | 只检查图文匹配。红色修饰轮子 |
| 只导入装配，没有描述 | 无。可以用 `--body-color blue` 单独要求检查主色 |

颜色提取只覆盖少量常见中英文短语。复杂、多色或否定描述建议显式给出 `--body-color`。原始描述交给生成器和图文评分，不会自动翻译。图文筛查默认阈值为 0.5，可用 `--min-score` 调整。`--no-visual` 可完全关闭外观检查。任何偏好都不参与机械合格判定。
