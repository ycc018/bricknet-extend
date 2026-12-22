# 决策器手工交换模式与旧任务

**正常运行请看[一体化流程](../pipeline/README.md)。** 双击 [run-pipeline.cmd](../run-pipeline.cmd) 自动完成卡丁车复验。下面专门介绍保留的 `python -m decision` 手工模式与旧版 `0.2` 任务，适合单独调试决策器。

在项目根目录操作。最方便的入口是双击 [run-decision.cmd](../run-decision.cmd)。它使用仓库内的卡丁车序列，在 CPU 上试装、复验、排序，打印结果目录和三维对照页路径。无需登录或调用云端 API。每次新建任务目录，不改原车。

也可以先按[根目录说明](../README.md)安装 BrickNet、验证器依赖和碰撞网格。下面的命令使用同一个安装好的 Python 环境。Windows 用户可直接把 `python -m decision` 换成 `.\run-decision.cmd`。如果已有项目环境，启动脚本依次查找根目录的 `.bricknet-env`、`.venv`、相邻项目的 `../BrickNet/.venv` 和系统 Python。

## 第一次运行看什么

~~~powershell
python -m decision run tests/models/n10-12101-0.path --compare --out output/decision/kart
~~~

| 打开哪个文件 | 能回答什么 |
| --- | --- |
| `README.md` | 当前是否合格，缺哪几项证据，推荐哪个版本 |
| `compare-C01.html` | 在同一视角比较原车和修复版，可拖动、缩放、切侧面和底面。颜色标出干涉及改动，使用本机碰撞网格 |
| `C01/v1/model.ldr`、`C01/v2/model.ldr` | 可以导入 LDraw 查看器的原车与优先送验版 |
| `C01/v2/model.path`、`stage-one.json` | 改装后的生成序列和本地复验记录。仅提供 LDraw 输入时没有生成序列 |
| `requests/`、`reports/` | 交给综合验证器的请求和已接收的完整回报。当前在途请求以 `decision.json` 的 `requests` 为准 |
| `decision.json` | 每次操作、故障、试装动作、残余与新增冲突、历史收益和预算消耗 |
| `pool.json`、`state.json` | 版本与证据，恢复任务所需的完整状态。不要手改 |
| `accepted/` | 仅在有合格版本时生成。入选前需要同一份 v0.2 报告的全部 13 个必检项为 PASS |

**WAITING** 表示有待回报的验证请求，程序已安全保存并退出。**STOPPED** 表示当前没有可再派发的动作或预算不足，检查 `reason` 和 `accepted`。**DELIVERED** 表示已达到交付数量。退出码 0 指本次处理完成，合格结论以报告为准。

## 把自己生成的候选送进来

~~~powershell
python -m decision run output/bricknet/一次运行/generated.jsonl --compare
python -m decision run tests/models/two-axles.ldr --external-first
python -m decision run tests/models/n09-12203-0.path --removable 6 9 --compare
python -m decision run tests/models/n10-12101-0.path --keep-tyres --min-studs --compare
~~~

- `.path` 是一条正常结束的装配序列，须保留末尾换行。允许局部试装及可选续写。
- `.ldr` 接受平铺装配。它能检查、送验和参与候选比较。原始搭建顺序不可由坐标可靠还原，因此这条入口不做自动编辑或前缀续写。
- `.jsonl` 每行取 `text` 序列或 `ldr` 相对文件名。可读 BrickNet 的 `generated.jsonl` 和温度实验的 `queue.jsonl`。`no_eos` 或 `truncated` 为真时跳过并记入 `invalid`。上游没提供结束标志时只能检查序列是否合法。忽略旧的初筛标签。
- 一个任务只处理同一描述。不同描述拆开运行。JSONL 缺少 `caption` 时，续写需要用 `--prompt` 给出原始描述。第一批已有输入由系统登记，决策器收到报告后选择下一步。
- `--protected 5 10` 保护零件及会带动它们的上级安装动作。`--removable 6 9` 只允许尝试移除本次干涉中的非轮组末端挡泥板。按编号授权限单条序列，编号从 0 开始。删除后的原编号映射保存在 `mapping`。
- `--keep-tyres` 保留轮胎型号。`--min-studs` 要求每个原支座的凸点连接数不减少。两者仍可允许更大范围的安装位置调整。自由续写无法保证这些约束，带约束的任务只用可核实的局部试装。
- `--external-first` 跳过第一轮本机检查，直接给所有现有候选生成 v0.2 请求。收到可定位的失败后，如有原始序列及局部预算，再运行本机验证器提取连接关系。外部检查和本机容差可能不一致，改装版始终需重新送验。

## 手工导入 0.2 报告

队友交付的验证器原生支持 `0.1`。已有等待中的旧任务，推荐直接运行 `python -m pipeline resume 任务目录 --compare`，由程序转换请求并保留两份报告，不要手改接口版本。以下步骤只给仍然使用手工交换的旧客户端。

1. 将任务目录下 `requests/` 中当前的请求和对应模型交给综合验证器。每个 `model_path` 相对于任务根目录。任务内候选号和版本可重复使用，请求号带任务标识。
2. 按[固定四轮车任务](car_task.json)回传 15 项完整快照。保留 `schema_version`、`candidate_id`、`version`、`request_id`。每个结果含 `check`、`status`、`code`、`reason` 和 `evidence` 数组。证据中的 `part_ids` 使用当前版本从 0 开始的实例号。首次受阻角写在 `first_blocked_deg`。跳过时可在证据中写 `depends_on`。
3. 先用 `assess` 单独核对，或直接用 `resume` 导入。将下面的示例文件路径替换为实际路径。一个任务目录同一时刻只运行一次写入命令。

~~~powershell
python -m decision assess request.json report.json
python -m decision resume output/decision/kart --reports report.json
python -m decision resume output/decision/kart --recheck C01 --evidence "已取得轴向止挡实测数据"
~~~

补检仅用于已收到完整回报、仍有必检项证据不足且没有明确失败的当前版本。请求中的可选字段 `recheck` 标明上次请求号、待补项和本次新依据。新依据应来自真实的条件或测量变化。程序拒绝同一版本重复使用相同说明，不能自动辨别说明是否属实。补检不会拼接旧证据，报告需重新列全 15 项。`assess` 只做两文件核对，只有 `resume` 会核对任务的当前指针、模型和有效请求。旧回报不会改判新版本。

三维页保存生成当时的局部比较和已有的整车报告结论。导入回报时页面保持不变，当前判定更新在 `README.md`。若后续又为其他车生成了改装版，在有本地网格的环境中用 `resume 任务目录 --compare` 生成新页面。

固定模板中红色车身、外观相似度属于两项偏好。它们只对已合格的车排序。原描述即便包含蓝色，模板也不会自动改为蓝色，外观未实测时不能据此宣称符合颜色要求。当前程序不推断描述中的新硬约束。

## 可选的本地生成

需要与项目生成环境匹配的 PyTorch、Transformers、PEFT、Accelerate、可用 CUDA 和本地权重。`--weights` 指向同时含有 `Qwen3-0.6B`、`BrickNet-0.6B-PT`、`BrickNet-0.6B-SFT` 的目录。默认从 `BRICKNET_DATA` 或其 `models` 子目录查找。未派发生成时不加载模型。所有路径均使用本地权重，参数固定为温度 0.8、top-k 20、top-p 0.95。

~~~powershell
$caption = "A small blue go-kart with a steering wheel and four rubber tires."
python -m decision run tests/models/n10-12101-0.path --prompt $caption --trials 0 --rollbacks 1 --resamples 1 --out output/decision/gpu1
python -m decision run tests/models/n10-12101-0.path --prompt $caption --trials 0 --rollbacks 1 --history output/decision/gpu1
~~~

第一条故意关闭局部试装，便于单独看回滚。第二条读取上次实际续写历史，预算独立计算。也可仅给 `--prompt` 和 `--resamples 1` 做一次从空池开始的测试。

| 选项 | 默认值 | 计费或停止规则 |
| --- | ---: | --- |
| `--target` | 1 | 只要当前合格车达到目标，就停止派发并取消其余待回报请求 |
| `--checks` | 250 | 阶段一完整调用、改装复验、综合请求每次各占一个名额。已发请求的回报不重复收费 |
| `--trials` | 500 | 同一任务全部候选共享。每种实际试装方案计一次，原车、可证明无效的组合和复用结果不占用 |
| `--seconds` | 900 | 累计主动调度时间。在操作边界检查，不强行打断已经启动的单次模型调用或验证。等待人工回报和文件写入不计入 |
| `--rollbacks`、`--resamples` | 0 | 两个独立的调用上限。默认不调用模型 |
| `--tokens` | 自动，最低 2560 | 每次整车补采样预留 4096 个新增词元，回滚预留 640。按实际长度扣除，截断、非法和重复仍计费 |
| `--seed` | 7201 | 逐次递增，对已借用的同条件历史跳过用过的种子 |

收益只在可行位置之间比较。同一原车版本、提示、故障、生成配置、验证配置及目标一致时，历史按不同种子统计。至少两个批次且出现正收益，才使用收益排名。默认 `--objective per_token` 计算每千新增 token 的局部初筛进展数，`one_try` 改看单次频率。没有可比正收益时先试数据较少且能保留较多原件的位置。两批只是工程上的试探下限，不表示统计显著。跨车型概率模型仍作离线研究，未用于强行淘汰新车。

## 回放与测试

~~~powershell
python -m decision.benchmark output/decision/replay52 --trials 100
python -m unittest discover -s tests -p "test_decision*.py"
python -m unittest discover -s tests
~~~

[卡丁车与 52 辆历史车的结果](a4.md)给出筛选和统计口径。重新运行时换一个尚不存在的输出目录。
