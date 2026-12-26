# 冷启动回滚与复验

运行时先沿用原来的预算、可行切点与同车同配置历史。若精确记录不足，决策器才为本地 BrickNet 续写估计冷启动收益。第三方生成器、变更的权重和不同验证配置继续按原策略探索。

## 指标

- `k` 是保留件数。序列从第 `k + 1` 件开始重写，保留轮毂且下一件是与它固定连接的轮胎才属于轮胎组。重写会影响该点后的完整后缀。
- `P = H / N`。按原车阶段一全部失败项及重写起点的作用分组，剔除本车原序列的摘要。至少需要两辆不同的参考车。样本不足显示空值，不估计为零。一次试验指一次续写，截断、解析失败等都计入分母。
- `C = min(640, max(1, 全序列 token 数 + 1 − 保留前缀 token 数))`。用当前车的 Qwen 分词器单独估计，末尾加一次结束符。实际计费仍用模型返回的新增 token 数，决策器保留足够完整尝试一次的预算。
- 默认收益为 `1000 × P / C`，`one_try` 目标只比较 P。在同等未充分尝试的可行位置中优先选择有正收益的位置。无可用数据就沿用保留件数较多的起点。正式输出仍需综合验证。

阶段一的命中要求修复原失败项、维持之前通过的检查、没有新的明确失败，并识别出四组一对一的轮胎和轮毂。验证器仍可能缺少防脱、重力或推行证据。不能把这个概率作为整车通过率。

## 数据及复现

归档来自本项目本地 BrickNet 回滚实验。原车见 `mechanical.models.jsonl`，试验索引来自 `order.example.csv` 和 `transfer.example.csv`。补充文件 `continuations.jsonl.gz` 只含试验标识、切点、种子、长度、截断标志和生成后缀。两个切点每辆车各试 12 或 24 次，共有 22 辆车和 768 条记录。采样温度 0.8、top-k 20、top-p 0.95，单次上限 640。归档只覆盖有初始碰撞的样本。

进入项目目录并使用已配置 BrickNet 的 Python 环境。第一步在现有网格库上重跑全部复验，第二步用本地原版分词器做留一车评估。

```powershell
python -m decision.rescore --output output/rescored.json
python -m decision.evaluate_groups --out output/leave-one-out.json
```

运行时只读已复验的 `stage-one.json.gz`，校验摘要和验证器参数。更改验收条件后应先重跑实验，审查结果后更新归档和摘要。两个命令默认都不会修改运行时数据。

本机复验得到 65/768 次阶段一命中，228 次截断，累计 333989 个生成 token。留一车评估在 18/22 辆车上找到可用的正收益数据，四辆沿用默认探索。在这 22 辆车的两个已测切点之间，分组策略和保留最长前缀策略的选择一致，均命中 41/384 次，花费 157548 个 token。现有样本尚未证明分组收益能提升选点效果。后续实验应加入更多不同故障与回滚位置，并按原车划分训练和评价样本。

## 阶段一命中后，能交付整车吗

以下结果来自[原车对照](../experiments/rollback-parents.example.json)、[续写后整车复验](../experiments/rollback-suffix.example.json)和[留一车预测](../experiments/rollback-estimates.example.json)。先对 768 条续写做阶段一筛查，只把命中的 65 条送去完整验证。每条最多试 5 次机械修改。未命中的 703 条没有做整车复验。

| 切点 | 续写次数 | 新增词元 | 阶段一命中 | 直接通过 13 项 | 机械修复后通过 13 项 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A，保留较长前缀 | 384 | 157,548 | 41 | 0 | 18 |
| B，保留较短前缀 | 384 | 176,441 | 24 | 0 | 6 |

65 条命中来自 15 辆原车，全都缺少轮组防脱证据。后续共生成 103 份完整报告，38 次尝试更换轴系，24 次得到合格车，14 次撤销修改。24 次成功对应 22 个不同的最终装配文件摘要，集中在 5 辆原车上。同一辆车的多次成功不能当作多辆原车。

另将最初的 22 辆原车直接交给机械修复，不生成新词元。共 27 份报告，1 辆合格，与上述 5 辆互不重叠。两条路线合并覆盖 6 辆。两组的总预算不同，不能直接据此比较策略优劣。这里的合格只指同一版整车的 13 项机械检查通过。

要查看每一辆原车的切点、分组依据、实际消耗、最终证据和不同尝试次数下的结果，可用仓库自带的三份记录生成本地网页。网页生成无需加载模型。

```powershell
python -m experiments.rollback_review --out output/rollback.html
```

如需从原车和已保存的续写序列重新验证，使用已配置网格和分词器的环境。请指定新目录，意外中断时可对前两条命令添加 `--resume`。

```powershell
python -m experiments.rollback_outcomes --control --out output/parents
python -m experiments.rollback_outcomes --out output/suffix
python -m decision.evaluate_groups --out output/cuts.json
python -m experiments.rollback_review --parents output/parents/results.json --suffix output/suffix/results.json --estimates output/cuts.json --out output/full.html
```
