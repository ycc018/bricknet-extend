"""补充实验。只用其他描述的旧车拟合，在新车上比较两个顺序，不接管线上决策。"""
import csv
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from . import replay


def _clip(r, cap):
    if not 0 < cap <= r.cap:
        raise ValueError("不能延长历史中的生成上限")
    return replace(r, cap=cap, tokens=min(r.tokens, cap), progress=r.progress if r.tokens <= cap else 0)


def censor(case, limit_a):
    return replay.Case(tuple(_clip(r, limit_a) for r in case.a), case.b)


def caption(name):
    return name.split("-")[0]


def predict(name, keep, cap, fit, sizes):
    """相似度只用前后缀件数。排除相同描述，不能替代真实相同上下文的历史。"""
    if not 0 < keep < sizes[name]:
        raise ValueError("切点不在当前原车内")
    total = progress = tokens = Fraction(0)
    for old, case in fit.items():
        if caption(old) == caption(name):
            continue
        for arm in (case.a, case.b):
            other = arm[0].keep
            d = abs(keep - other) + abs((sizes[name] - keep) - (sizes[old] - other))
            weight = Fraction(1, 1 + d)
            for record in arm:
                trial = _clip(record, cap)
                total += weight
                progress += weight * trial.progress
                tokens += weight * trial.tokens
    if not total:
        raise ValueError("没有可参考的其他原车")
    return progress / total, tokens / total


def choices(a, b):
    pa, ca = a
    pb, cb = b
    return dict(A="A", B="B", random="random", cost="A" if ca <= cb else "B",
                rate="A" if pa >= pb else "B", ratio="A" if pa * cb >= pb * ca else "B")


def forecast(fit, sizes, positions, limit_a):
    if set(fit) & set(positions):
        raise ValueError("预测车不能与拟合车重复")
    output = {}
    for name, (a, b) in positions.items():
        first = predict(name, a, limit_a, fit, sizes)
        second = predict(name, b, 640, fit, sizes)
        output[name] = dict(choices(first, second), pa=first[0], ca=first[1], pb=second[0], cb=second[1])
    return output


def compare(fit, test, sizes, limit_a):
    if {r.seed for c in fit.values() for r in c.a} & {r.seed for c in test.values() for r in c.a}:
        raise ValueError("两组观测需要不同的随机种子")
    predicted = forecast(fit, sizes, {n: c.keeps for n, c in test.items()}, limit_a)
    detail = {}
    for name, orig in test.items():
        orders = replay.evaluate(censor(orig, limit_a), budget=limit_a + 640)
        detail[name] = {p: replay.score(predicted[name][p], *orders)
                        for p in ("A", "B", "random", "cost", "rate", "ratio")}
    return predicted, detail


def example():
    fit, _ = replay.example()
    with Path(__file__).with_name("transfer.example.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    sizes = {r["case"]: int(r["parts"]) for r in rows}
    if any(int(r["parts"]) != sizes[r["case"]] for r in rows):
        raise ValueError("同一原车的件数不一致")
    test = replay.group([r for r in rows if r["case"] not in fit], cap=640)
    return fit, test, sizes


def main():
    fit, test, sizes = example()
    for cap in (640, 320):
        pred, scores = compare(fit, test, sizes, cap)
        disagree = sum(x["ratio"] != x["rate"] for x in pred.values())
        print(f"A={cap}, B=640, {len(test)} cases, {disagree} disagreements")
        for p in next(iter(scores.values())):
            m = replay.average(scores, p)
            print(f"  {p:<8} {float(m.success):7.2%} {float(m.tokens):8.2f}")


if __name__ == "__main__":
    main()
