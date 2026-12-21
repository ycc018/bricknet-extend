"""两处静态回退的离线比较。只读每次续写的结果，不需要生成模型。"""
from collections import defaultdict
import csv
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import mean

from .gain import Batch, choose_rollback
from .order import plan_pair


POLICIES = ("A", "B", "random", "cost", "rate", "ratio", "budget")
BUDGETS = (640, 960, 1280)


@dataclass(frozen=True)
class Case:
    a: tuple[Batch, ...]
    b: tuple[Batch, ...]

    @property
    def keeps(self):
        return self.a[0].keep, self.b[0].keep


@dataclass(frozen=True)
class Metrics:
    success: Fraction
    tokens: Fraction


def group(rows, *, cap):
    """每个位置每个种子恰好一次，同车两个位置使用相同的种子集合。"""
    grouped = defaultdict(lambda: {"A": [], "B": []})
    for r in rows:
        if r["arm"] not in ("A", "B"):
            raise ValueError("未知动作")
        grouped[r["case"]][r["arm"]].append(Batch(
            r["case"], cap, int(r["keep"]), int(r["seed"]), 1, int(r["hit"]), int(r["tokens"])))
    if not grouped:
        raise ValueError("空数据")
    cases = {}
    for name, pair in grouped.items():
        a, b = tuple(pair["A"]), tuple(pair["B"])
        seeds = {r.seed for r in a}
        if (len(a) != len(b) or len(a) != len(seeds) or len(seeds) < 2
                or seeds != {r.seed for r in b}
                or any(len({r.keep for r in arm}) != 1 for arm in (a, b))
                or a[0].keep <= b[0].keep):
            raise ValueError("需要两个位置，A 比 B 保留更多零件，且各批次一一对应")
        cases[name] = Case(a, b)
    return cases


def check_split(fit, test):
    if not fit or fit.keys() != test.keys():
        raise ValueError("原车集合不匹配")
    for name, case in fit.items():
        other = test[name]
        if case.keeps != other.keeps or case.a[0].cap != other.a[0].cap:
            raise ValueError("位置或生成上限不匹配")
    if {r.seed for c in fit.values() for r in c.a} & {r.seed for c in test.values() for r in c.a}:
        raise ValueError("估计与复核种子重合")


def policies(case, *, budget):
    """只传估计集。一律保留两个固定位置基线。无正例时，实验用 A 回放。"""
    a, b = case.keeps
    sample = case.a + case.b
    config = dict(context=sample[0].context, cap=sample[0].cap, max_keep=a, remaining_tokens=budget)
    if budget < sample[0].cap:
        raise ValueError("不足一次额度")
    ratio = choose_rollback((a, b), sample, objective="per_token", **config)
    rate = choose_rollback((a, b), sample, objective="one_try", **config)
    pair = plan_pair((a, b), sample, **config)
    if pair.reason not in ("ranked", "no_progress"):
        raise ValueError("记录不足以比较")
    label = {a: "A", b: "B", None: "A"}
    cost = "A" if sum(r.tokens for r in case.a) <= sum(r.tokens for r in case.b) else "B"
    return dict(A="A", B="B", random="random", cost=cost, ratio=label[ratio.selected],
                rate=label[rate.selected], budget=label[pair.selected], reason=pair.reason)


def _play(first, second, budget):
    successes = tokens = pairs = 0
    for r in first:
        for s in second:
            if r.seed == s.seed:
                continue
            pairs += 1
            tokens += r.tokens
            successes += r.progress
            if not r.progress and budget - r.tokens >= s.cap:
                tokens += s.tokens
                successes += s.progress
    return Metrics(Fraction(successes, pairs), Fraction(tokens, pairs))


def evaluate(case, *, budget):
    """跨不同批次离线回放两种顺序。配对复用样本，不能把配对数当成独立次数。"""
    if budget < case.a[0].cap:
        raise ValueError("不足一次额度")
    return _play(case.a, case.b, budget), _play(case.b, case.a, budget)


def score(policy, ab, ba):
    if policy == "random":
        return Metrics((ab.success + ba.success) / 2, (ab.tokens + ba.tokens) / 2)
    return {"A": ab, "B": ba}[policy]


def compare(fit, test, budget):
    check_split(fit, test)
    detail = {}
    for name, case in fit.items():
        selected = policies(case, budget=budget)
        orders = evaluate(test[name], budget=budget)
        detail[name] = {p: score(selected[p], *orders) for p in POLICIES}
    return detail


def average(detail, policy):
    return Metrics(mean(r[policy].success for r in detail.values()),
                   mean(r[policy].tokens for r in detail.values()))


def example():
    with Path(__file__).with_name("order.example.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if {r["split"] for r in rows} != {"fit", "test"}:
        raise ValueError("缺失或未知分组")
    return tuple(group([r for r in rows if r["split"] == split], cap=640) for split in ("fit", "test"))


def main():
    fit, test = example()
    for budget in BUDGETS:
        detail = compare(fit, test, budget)
        print(f"{budget} tokens, {len(detail)} cases")
        for policy in POLICIES:
            result = average(detail, policy)
            print(f"  {policy:<8} {float(result.success):7.2%} {float(result.tokens):8.2f}")


if __name__ == "__main__":
    main()
