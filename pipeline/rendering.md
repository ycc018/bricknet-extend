# 决策器怎样调用 Blender

**验证器负责评分，决策器负责选车，Blender 负责出图。** 仓库里的 [v0.2.0 渲染器](../renderer/README.md) 会按所选 LDR 重建几何、颜色和相机。无需 Trail 4 样例包或 `geo.npz`。

| 想看什么 | 谁来调用 | 输出 | 改变选车结果吗 |
| --- | --- | --- | --- |
| 颜色与图文匹配依据 | 验证器按外观偏好调用 PyBullet | 4 张 320 × 320 验证图 | 只影响组内偏好排序 |
| 待实物验证组首选 | 无正式合格车且任务已停止时用 `--render` | 1920 × 1440 标准图和场景 | 保持证据不足，不能进入 `accepted/` |
| 某一版候选长什么样 | 手动运行 `preview` | 1920 × 1440 标准图和场景 | 不改变。失败、待复核版本也能查看 |
| 选中的车如何展示 | 任务加 `--render` 或事后运行 `render` | 3840 × 2880 高清图和场景 | 不改变。只有完成选优才出图 |

上表中 `preview` 是**主流程查看候选的命令**，它调用渲染器的 `standard` 档。渲染器另有 `--quality preview` 的 800 × 600 快速试灯档，独立调试时可用。

~~~mermaid
flowchart TD
    A[生成或导入候选] --> B[验证器提交综合报告]
    B --> C[决策器检查版本、报告完整性和 13 项必检]
    C -->|失败或证据不足| D[按原策略修复、切换或待复核]
    D -->|已停止且无合格车，仅缺卡扣防脱证据| N[开启渲染时只预览组内首选]
    C -->|必检全过| E[完成批次比较，按偏好选优]
    E -->|数量不足| F[按原策略继续或停止，暂不出高清图]
    E -->|目标达到| G[保存入选模型、请求、报告和任务状态]
    G --> H{本次启用高清渲染}
    H -->|否| I[登记待渲染]
    H -->|是| J[每辆入选车独立调用一次 Blender]
    J --> K[复核版本、图片和场景]
    K -->|成功| L[把图片和场景链接写到结果页]
    K -->|失败| M[保留验收结论，记录错误，允许单独重试]
~~~

## 先跑一个正例

在仓库根目录操作。主流程按[项目安装说明](../README.md#快速复现)准备碰撞网格和 Python 环境，主环境用 `pillow` 检查 PNG。Blender 按[渲染器安装说明](../renderer/README.md#首次配置)使用独立的 `.bricknet-render-env` 和 GLB。Windows 脚本在未设置 `BRICKNET_DATA` 时查找 `.bricknet-data` 和相邻的 `../BrickNet/weights`。请确保同一数据根目录里同时有 `cvx` 和 `glb`。

以下命令使用仓库自带的带胎双轴底盘，无需生成模型和 SigLIP。`--no-visual` 只关闭外观偏好筛查。交付所需的 13 项必检照常执行。`--out` 请指定尚未创建的目录。

~~~powershell
$task = "output/pipeline/demo-hd"
.\run-pipeline.cmd run tests/models/two-axles-tyres.ldr --no-visual --out $task --render
Get-Content "$task/display.json" -Encoding UTF8
~~~

打开任务目录的 `README.md` 查看模型、报告、高清图和可编辑场景。已有[外观验证资源](../experiments/phase4/README.md)时，可换个输出目录，去掉 `--no-visual`，增加 `--prompt "A red chassis with four black tires"`，再看四张验证图。跨平台可把 `.\run-pipeline.cmd` 换成主环境的 `python -m pipeline`。

## 只看候选、补图或重画

下面的命令都不会重新生成或重新验证车辆。`review` 适用于已停止的任务。其余命令按需预览或补画正式成品。

~~~powershell
# 对已有的 STOPPED 任务更新待实物验证名单，优先复用同一请求、版本和模型的标准图
.\run-pipeline.cmd review 任务目录 --render

# 指定版本，单独生成标准六视图。省略 --version 时查看该候选的当前版本
.\run-pipeline.cmd preview $task --candidate C01 --version 1 --render-views all

# 补画最终入选车。已有完整图片和场景时直接返回原路径
.\run-pipeline.cmd render $task

# 需要切换背景、改用六视图或替换已有成品时再加 --force
.\run-pipeline.cmd render $task --render-views all --render-background white --force
~~~

- `run` 和 `resume` 默认在选定后登记待渲染。加 `--render` 可让主流程自动调用一次仓库里的渲染器。单独的 `render` 和 `preview` 已经启用渲染。
- 默认用 `--render-views perspective` 输出透视主图。改用 `all` 时一次调用出齐主图、前、后、左、右和俯视图。两种模式都会输出包含六台相机的 `model.blend`。
- `--render-background` 支持 `studio`、`white`、`transparent`。设备默认 `cpu`，可用 `--render-device gpu`。若显存不足，保留任务并用 `render` 改为 CPU 重试。
- `--render-python` 指定独立渲染环境的 Python。单次进程超时由 `--render-timeout` 设置，默认 3600 秒，独立于修复预算。
- `--force` 创建新目录，保留旧文件。新一次失败时结果页不复用旧图。已有有效成品时，仅更换选项不会触发重画。

## 程序对接

[主流程](runtime.py)先落盘，再由[展示模块](display.py)检查 `DELIVERED`、`TARGET_REACHED`、入选集合和对应报告。单车 `ELIGIBLE`、部分达到目标或进程返回 0 都不足以触发最终出图。v0.1 的 `model_path` 相对请求文件所在目录解析。验证报告保持原样。

[渲染适配层](renderers.py)在仓库根目录执行下列形式的命令。模型和输出目录均传绝对路径，`model.ldr` 是本次入选装配的独立副本。最终使用 `high`，手动预览使用 `standard`。

~~~text
python -B -m renderer <model.ldr> --quality high --views perspective --background studio --device cpu --output <本次目录>
~~~

接其他后端时，命令行可用 `--renderer 可信模块名` 替代 `--render`，模块需接受上面的参数并在本次目录输出 `perspective.png`。选择 `all` 时需输出全部六张同尺寸图片。仓库的渲染器还必须生成非空 `model.blend`，并与对应分辨率匹配。Python 可向 `drive(..., renderer=函数)` 传入 `(model: Path, directory: Path, quality: str) -> Path`，返回本次目录中的 PNG 路径。命令和解释器仅由操作者选择，任务文件不会指定可执行程序。

## 根据状态排查问题

先读任务目录 `decision.json` 的 `status` 和 `accepted`。展示状态见 `display.json` 的 `items`，也同步到 `decision.json` 的 `display`。每项的 `request_id`、`candidate_id`、`version` 与选定版本一致，路径以任务目录为基准。

| 状态 | 含义 | 下一步 |
| --- | --- | --- |
| 无展示记录 | 还没选出足够的合格车 | 查看失败项和待补证据。想先看候选时用 `preview` |
| `PENDING` | 已选定，未启用渲染 | 运行 `render` |
| `RUNNING` | 正在出图，同一任务有进程锁 | 若渲染进程已意外退出，用 `render` 重试 |
| `READY` | 本次输出已通过检查 | 打开 `image_path` 和 `scene_path`。导出六视图时另看 `view_paths` |
| `FAILED` | 缺文件、进程异常、超时、文件损坏或出图期间版本变化 | 检查 `error`、`stderr` 和本次子目录的 `stderr.log`，确认原车和报告完整后运行 `render` |

`render` 和 `preview` 只有所需输出都可用才返回 0，其他情况返回 2。`run` 和 `resume` 的验收结论独立保留。主图通过 PNG 解码检查后才发布。后续调用检查模型、请求、报告和已发布文件的摘要，避免引用其他版本的旧图。

- 验证器的低分辨率证据在 `reports/<请求号>.views/`。
- 标准预览单独保存在 `previews/<候选>-v<版本>/standard-*/`，含 `preview.json`。
- 最终成品保存在 `display/<请求号>/high-*/`。每次结束后在本次目录单独保存 `render.json`，方便回看重试前的错误。跨机器交接请复制整个任务目录，或把图片和场景一起发给接收方。

## 回归检查

~~~powershell
# 主环境，用轻量样例覆盖选优、版本、出图失败、并发和重试
python -m unittest discover -s tests -p test_display.py -v

# 独立渲染环境，实际导出六视图并打开场景，需配置 BRICKNET_DATA
& .\.bricknet-render-env\Scripts\python.exe -B -m unittest renderer.test_renderer -v
~~~
