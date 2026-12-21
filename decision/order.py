"""同一原车的两个可行回退位置，遇到首次阶段进展即停。"""
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable

from .gain import Batch, Estimate, choose_rollback


@dataclass(frozen=True)
class Order:
    first: int
    second: int  # 只有失败后仍能预留一次完整额度，才允许启动
    continue_probability: Fraction
    success: Fraction
    expected_tokens: Fraction


@dataclass(frozen=True)
class PairPlan:
    selected: int | None
    reason: str
    orders: tuple[Order, ...] = ()


def _evaluate(first: Estimate, second: Estimate, records: list[Batch],
              budget: int, cap: int) -> Order:
    """假设后一次从原版独立取样。失败与耗费可以相关。"""
    if budget >= 2 * cap:
        retry_count = first.attempts - first.progress
    elif budget == cap:
        retry_count = 0
    else:
        # 一批的总用量不足以识别余钱够用的失败次数。
        if any(row.attempts != 1 for row in records):
            raise ValueError("中间预算需要逐次记录，不能用整批平均成本代替失败费用")
        retry_count = sum(row.progress == 0 and row.tokens <= budget - cap for row in records)
    q = Fraction(retry_count, first.attempts)
    success = Fraction(first.progress, first.attempts) + q * Fraction(second.progress, second.attempts)
    cost = Fraction(first.tokens, first.attempts) + q * Fraction(second.tokens, second.attempts)
    return Order(first.keep, second.keep, q, success, cost)


def plan_pair(keeps: Iterable[int], history: Iterable[Batch], *, context: str,
              max_keep: int, cap: int, remaining_tokens: int, can_continue: bool = True,
              min_batches: int = 2) -> PairPlan:
    """在两个位置各至多试一次的约束下，先最大化进展概率，再最小化平均消耗。

    同一故障、同一原版、同一配置。两个位置均须有足够历史。硬预算每次预留 cap，
    结束按实际新增 token 结算。返回首选和两个顺序的估计，调用方仍须在第二次
    尝试前核对报告、原版、可用性及剩余额度。仅适合串行、失败分支丢弃的场景。
    """
    cuts = tuple(keeps)
    if len(cuts) != 2 or cuts[0] == cuts[1]:
        raise ValueError("需要两个不同的回退位置")
    if type(remaining_tokens) is not int or remaining_tokens < 0:
        raise ValueError("须提供非负整数预算")
    rows = tuple(history)
    base = choose_rollback(cuts, rows, context=context, max_keep=max_keep, cap=cap,
                           min_batches=min_batches, remaining_tokens=remaining_tokens,
                           can_continue=can_continue)
    if base.excluded:
        return PairPlan(None, "no_feasible_pair")
    if base.reason in ("unavailable", "budget"):
        return PairPlan(None, base.reason)
    if base.need_data:
        return PairPlan(None, "need_data")
    if base.reason != "ranked":
        return PairPlan(None, base.reason)
    a, b = base.ranking
    orders = []
    for first, second in ((a, b), (b, a)):
        records = [r for r in rows if r.keep == first.keep and r.cap == cap and r.context == context]
        orders.append(_evaluate(first, second, records, remaining_tokens, cap))
    orders.sort(key=lambda o: (o.success, -o.expected_tokens, o.first), reverse=True)
    return PairPlan(orders[0].first, "ranked", tuple(orders))
