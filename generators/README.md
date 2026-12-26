# 替换生成器

主流程只通过 [Generator](./__init__.py) 要求一个候选。一个任务共用一个生成器实例。加载模型、把外部格式转成约定格式、设置采样参数都放在适配器里。验证、试装、选车和重试次数留给主流程。

## 先看可运行示例

在仓库根目录运行。Windows 可把 `python -m pipeline` 换成 `.\run-pipeline.cmd`。

### 根据车型搭建

~~~powershell
python -m pipeline run --generator builder --prompt "一辆白色警车，四个黑色轮胎" --count 2 --seed 7202
python -m pipeline run --generator builder --prompt "A green pickup truck" --no-visual
~~~

[builder.py](builder.py) 识别车型与主色，由[双轴底盘](../assembly/axles.py)、座舱、灯组和车型专属部件组成平铺 LDraw。警车加警灯，卡丁车使用开放座舱和方向盘，皮卡保留货斗，跑车带尾翼。它与 BrickNet 自由采样共用验证器，前者不会调用语言模型，后者不会在失败后偷偷替换为规则车。

| 选项 | 取值 |
| --- | --- |
| 车型 | 轿车、警车、卡丁车、皮卡、跑车 |
| 车身 | 红、蓝、绿、黄、白、黑、灰、橙。描述有歧义时可用 `--body-color` 单独指定 |
| 轴距 | 偶数种子为 120 LDU，奇数为 80 LDU，对应 48 mm 和 32 mm |
| 数量 | 首批与补采样合计至多两次，不支持回滚续写。想交付两个版本须加 `--target 2` |

结构化卡丁车支持单座与双座，默认单座。双座版在两侧并排装座椅，方向盘偏向驾驶位，后灯移到尾翼两端。可以输入「绿色双座卡丁车，带方向盘和四只黑色轮胎」。其他车型未实现可指定座位数、任意花纹、实车转向或齿轮传动。语言模型采样和参数化搭建的成绩应分开报告。

### 混合生成

~~~powershell
python -m pipeline run --generator hybrid --prompt "A small orange sports car with a black rear spoiler and four black wheels." --seed 971031 --resamples 2 --seconds 1200
~~~

[hybrid.py](hybrid.py) 沿用双轴底盘，把顶板作为序列根节点。英文需求尽量保留车身细节，中文按五类车型和八种颜色映射成简短英文描述，外观核对仍使用原文。每次最多生成 1536 个新词元。按树的父子顺序试装，只保留能以凸点连接的上部车身，排除底盘下方、越界、重复行走机构、网格缺失或与现有结构穿插的零件。父件被排除时跳过整个子树。

车身装入少于四件会记为 `INSUFFICIENT_BODY`。这是防止裸底盘入选的最低条件，无法证明座舱或尾翼完整。任务记录保留生成的前缀、续写、装入的件数和过滤原因。形成的装配要通过正常的 13 项必检，可整车补采样，不支持回滚续写，也不套用自由生成的回滚概率。没有成功时不会补入规则车型。

### 预装部件

~~~powershell
python -m pipeline run --generator guided --prompt "红色双座卡丁车，带方向盘和四只橡胶轮胎" --seed 971003 --resamples 2 --seconds 1200
~~~

[guided.py](guided.py) 先按车型预装部件，再把这段装配作为输入交给 BrickNet 续写。卡丁车预装一个或两个座椅和方向盘，跑车装尾翼，皮卡装货斗围板和挡风玻璃，小轿车装车窗和车顶，警车另加警灯。小轿车可以单独指定车顶颜色，例如「蓝色小车，白色车顶」。

预装件不计入模型贡献。每次最多生成 1536 个新词元，仍需将模型新生成的至少四个零件实际接入装配，再走相同的整车检查。要求的部件已预装也可能因续写不足而失败。此模式不支持否定描述和回滚续写，可用补采样再试。对照实验将预装模式单列，便于区分预设结构和模型生成能力。

当前版本 `guided-v2` 会保护已指定的卡丁车座位数、方向盘和皮卡货斗中央开口。续写中重复的指定座椅、方向盘或进入预留空间的零件会连同其子分支一起滤掉。判定使用已知零件与保守包围盒，不能证明乘员空间或实际载货能力。旧任务仍可查看，旧版未完成的预装采样需重新开始。

### 固定底盘示例与自由采样

~~~powershell
python -m pipeline run --generator generators.chassis:create --prompt "A blue car" --no-visual
python -m pipeline run --generator bricknet --prompt "A blue car" --count 2 --resamples 1
~~~

第一条调用 [chassis.py](chassis.py)，用验证器的带胎双轴样例做固定底盘，按简单描述改色，再经过相同的 13 项验证。此示例用于检查接口，不代表自由生成能力。它不加载模型，消耗 0 个词元，仍消耗生成次数和复验次数。同色重复采样会去重。第二条使用本地 BrickNet，需要 CUDA 和生成权重。

## 只接一个函数

假设你已经有一个输出平铺 LDraw 的函数 `my_backend.build_car(prompt, seed)`。在仓库根目录新建 `my_generator.py`，将下列示例中的后端接到自己的代码。

~~~python
from my_backend import build_car


class MyGenerator:
    identity = "my-backend-v1"
    supports_prefix = False
    full_cap = 0  # 示例是无语言模型的几何程序

    def __call__(self, prompt, prefix, seed):
        if prefix:
            raise ValueError("该生成器仅支持整车")
        text = build_car(prompt, seed)
        return {"ldr": text, "tokens": 0, "truncated": False}


def create(*, weights=None):
    return MyGenerator()
~~~

~~~powershell
python -m pipeline run --generator my_generator:create --prompt "A red car" --count 3 --resamples 1
~~~

无需改注册表。也可以在 Python 中注入自己的生成器实例，词元预算与命令行使用同一套默认值。

~~~python
from generators import resolve
from pipeline.controller import Engine, Limits
from pipeline.runtime import drive

engine = Engine(
    "blue-demo", "A blue car", sampler=resolve("generators.chassis:create"),
    limits=Limits(initial=1, external_first=True), preferences={},
)
result = drive(engine, "output/pipeline/blue-demo")
print(result["status"], result["accepted"])
~~~

请给新任务使用独立输出目录。本例的 `preferences={}` 仅开启 13 项必检。CLI 中的模块会执行本地 Python 代码，只选择可信模块。恢复时若还有可能调用自定义生成器，必须再次显式指定同一 `--generator`，程序核对身份。任务文件不会自动导入插件。

## 调用约定

| 字段 | 要求 |
| --- | --- |
| `create(*, weights=None)` | 返回可调用对象。可用 `--weights` 传入 `Path`，也可在第一次调用时再加载模型 |
| `identity` | 非空字符串。模型、权重或采样策略变动后更新标识，隔离不同条件下的回滚历史 |
| `supports_prefix` | 布尔值。只有能保留 BrickNet 原始前缀并返回后缀的生成器才填 `True` |
| `full_cap` | 可选。一次整车采样的最大新增词元数，0 至 4096，省略时按 640 预留。无词元的几何程序可填 0 |
| `prompt` | 同一次任务的原始描述 |
| `prefix` | 首批和整车补采样传空串。回滚时是完整、不可改动的 BrickNet 装配前缀 |
| `seed` | 此次调用的随机种子。由调度器分配，程序将其写入 `decision.json` |
| `tokens` | 实际新增词元数。序列至少 1，LDraw 可为 0，不能超过本次预留额度 |
| `truncated` | 真布尔值。为真时记录 `NO_EOS` 并计费，禁止把截断样本当成完整模型 |

每次调用只返回一次尝试，以下内容字段三选一。

| 内容 | 可以做什么 |
| --- | --- |
| `{"rejected": "INSUFFICIENT_BODY", "tokens": n, "truncated": False}` | 仅限非回滚生成。也支持 `INVALID_SEQUENCE` 和 `NO_EOS`。仅 `NO_EOS` 对应截断。失败尝试仍须报告实际新增词元，至少为 1 |
| `{"ldr": 平铺LDraw文本, "tokens": 0, "truncated": False}` | 去重、综合验证、选择和整车补采样。交付实际文件内容，路径字符串无效。没有装配顺序，当前不进行依赖生成树的局部编辑或回滚 |
| `{"continuation": 序列文本, "tokens": n, "truncated": False}` | 空前缀时返回完整 BrickNet 序列，含末尾换行。可据此建立零件顺序和依赖关系，进行局部修复。回滚时只返回新增后缀，单次最多 640 个词元。系统拼接并校验保留部分的装配动作和空间位姿 |

模型违反格式或抛出异常时，任务记录 `generator_error` 并停止继续调用该生成器。已成功生成的候选仍走验证。可解析失败的序列、重复或截断仅记为该次无效样本。每次改装后要重新验证。插件不能提交“合格”标志代替验证。

## BrickNet 默认适配器

[bricknet.py](bricknet.py) 使用 Qwen3-0.6B，依次合并 BrickNet PT 和 SFT 权重。温度 0.8，top-k 20，top-p 0.95。完整生成最多 4096 个新增词元，回滚最多 640 个。只在实际调用时读取本地文件。

先按[仓库首页](../README.md)安装基础依赖和网格，再安装与本机 CUDA 匹配的 PyTorch、Transformers 4.57.x、PEFT 和 Accelerate。按[上游 BrickNet](../BrickNet/README.md)准备权重。用 `--weights` 指向下方的父目录，或者放在 `BRICKNET_DATA/models` 下，也支持直接放在 `BRICKNET_DATA` 下。

~~~text
models/
  Qwen3-0.6B/
  BrickNet-0.6B-PT/
  BrickNet-0.6B-SFT/
  siglip2-base-patch16-224/   可选，仅用于图文评分
~~~

已有序列或文件时，可用 `python -m pipeline run 文件名 --no-visual` 在 CPU 上验证。已有 `.jsonl` 支持每行一个 `text` 序列，或相对于 JSONL 所在目录的 `ldr` 文件名。文件导入约定与生成器直接返回的 LDraw 文本分开。外部程序也可先写文件，再调用命令行，完全不加载生成插件。
