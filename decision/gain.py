"""比较同一候选、同一故障、同一续写配置下的可行前缀。"""
import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterable, Mapping


def screen_passed(before: Mapping[str, str], after: Mapping[str, str] | None, *,
                  target: str) -> bool:
    """同一组检查的阶段性进展。未结束、解析出错时传 None，仍要占一次观测。

    仅传需要比较的检查，使用固定的名字与标准。新旧结果都由调用方校验来源。
    其他项的 UNKNOWN 不能代替目标的 PASS，也不能使这辆车合格。
    """
    if before.get(target) != "FAIL":
        raise ValueError("目标必须是原报告中的明确失败项")
    states = ("PASS", "FAIL", "UNKNOWN", "SKIPPED")
    if any(s not in states for group in (before, after or {}) for s in group.values()):
        raise ValueError("无效的检查状态")
    if after is None or after.get(target) != "PASS" or "FAIL" in after.values():
        return False
    return all(name in after and (s != "PASS" or after[name] == "PASS")
               for name, s in before.items())


def _integer(n, low=0):
    return type(n) is int and n >= low


def _context_ok(context, cap):
    return isinstance(context, str) and context.strip() and _integer(cap, 1)


@dataclass(frozen=True)
class Batch:
    """一批独立观测。分母含未结束、解析失败和复验未达到目标的续写。"""

    context: str
    cap: int
    keep: int
    seed: int
    attempts: int
    progress: int
    tokens: int

    def __post_init__(self):
        if (not _context_ok(self.context, self.cap) or not _integer(self.keep, 1)
                or not _integer(self.seed) or not _integer(self.attempts, 1)
                or not _integer(self.progress) or self.progress > self.attempts
                or not _integer(self.tokens, self.attempts) or self.tokens > self.cap * self.attempts):
            raise ValueError("批次标识、保留件数、观测次数或新增 token 数无效")


@dataclass(frozen=True)
class Estimate:
    keep: int
    batches: int
    attempts: int
    progress: int
    tokens: int

    @property
    def rate(self) -> float:
        return self.progress / self.attempts

    @property
    def mean_tokens(self) -> float:
        return self.tokens / self.attempts

    @property
    def per_1000(self) -> float:
        return 1000 * self.progress / self.tokens


@dataclass(frozen=True)
class Choice:
    """selected 由历史评分得出。probe 只在无正收益可选且缺记录时提示试探位置。"""

    selected: int | None
    reason: str
    ranking: tuple[Estimate, ...]
    need_data: tuple[int, ...]
    excluded: tuple[int, ...]
    probe: int | None


def choose_rollback(keeps: Iterable[int], history: Iterable[Batch], *, context: str,
                    max_keep: int, cap: int, objective: str = "per_token",
                    remaining_tokens: int | None = None, can_continue: bool = True,
                    min_batches: int = 2) -> Choice:
    """给一个版本、一个修复目标排序。max_keep 已含静态边界等硬限制。

    context 应绑定原车版本、故障、目标标准及生成、验证配置。相同上下文的
    普通续写按 keep 合并，同一 keep 和 seed 只能有一批。不同提示不可合并。
    返回值不能用作整车通过结论或不同车辆之间的通用成功率。
    """
    if (not _context_ok(context, cap) or not _integer(max_keep) or not _integer(min_batches, 1)
            or objective not in ("per_token", "one_try") or type(can_continue) is not bool
            or (remaining_tokens is not None and not _integer(remaining_tokens))):
        raise ValueError("评分配置无效")
    candidates = tuple(keeps)
    if any(not _integer(k) for k in candidates):
        raise ValueError("保留件数须为非负整数")
    cuts = sorted(set(candidates), reverse=True)
    eligible = {k: {} for k in cuts if 0 < k <= max_keep}
    excluded = tuple(k for k in cuts if k not in eligible)
    for row in history:
        if row.context != context or row.cap != cap or row.keep not in eligible:
            continue
        by_seed = eligible[row.keep]
        if row.seed in by_seed:
            raise ValueError("同一位置的同一随机种子被重复统计")
        by_seed[row.seed] = row

    scores = []
    pending = []
    for k, by_seed in eligible.items():
        rows = by_seed.values()
        if len(rows) < min_batches:
            pending.append(k)
            continue
        scores.append(Estimate(k, len(rows), sum(b.attempts for b in rows),
                               sum(b.progress for b in rows), sum(b.tokens for b in rows)))

    def key(e):
        # 精确比较比值，避免显示精度影响并列处理。
        denominator = e.tokens if objective == "per_token" else e.attempts
        return Fraction(e.progress, denominator), e.keep

    scores.sort(key=key, reverse=True)
    selected = None
    if not eligible:
        reason = "no_feasible_cut"
    elif not can_continue:
        reason = "unavailable"
    elif remaining_tokens is not None and remaining_tokens < cap:
        reason = "budget"
    elif scores and scores[0].progress > 0:
        reason, selected = "ranked", scores[0].keep
    else:
        reason = "need_data" if pending else "no_progress"
    probe = None
    if reason == "need_data":
        # 仅在有试验额度时考虑。优先补最少批次，再选能保留更多原结构的位置。
        probe = min(pending, key=lambda k: (len(eligible[k]), -k))
    return Choice(selected, reason, tuple(scores), tuple(pending), excluded, probe)


REFERENCE = Path(__file__).with_name("reference.yaml")


def reference_settings(cfg):
    """Validate the historical static experiment before using its archived outcomes."""
    expected = _example()["check_config"]
    observed = {k: cfg[k] for k in expected}
    if observed != expected or cfg["fit_tolerance_ldu"] != expected["static_tolerance_ldu"]:
        raise ValueError("检查配置已改变，不能复用示例历史")
    return observed


def _example():
    return json.loads(Path(__file__).with_name("gain.example.json").read_text(encoding="utf-8"))


def example_plan(text):
    """只在示例车与历史记录对齐时，演示静态上限到评分的衔接。"""
    import bricknet as bn
    from verifier import verify
    from .rollback import static_plan

    data = _example()
    if hashlib.sha256(text.encode()).hexdigest() != data["source_sha256"]:
        raise ValueError("原始序列已改变，不能复用示例历史")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(bn.parse_sample(text).tree))
    report = verify(ldr, required_wheels=4, config=REFERENCE)
    reference_settings(report["config"])
    plan = static_plan(text, ldr, report)
    if plan is None or plan.candidates != (16, 15, 14):
        raise ValueError("无法复现示例故障，请检查网格及验证器版本")
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description="用示例车历史比较续写位置，不调用生成器")
    parser.add_argument("--objective", choices=("per_token", "one_try"), default="per_token")
    parser.add_argument("--remaining-tokens", type=int, help="下一次续写可用的新增 token 预算")
    args = parser.parse_args(argv)
    if args.remaining_tokens is not None and args.remaining_tokens < 0:
        parser.error("剩余预算不能为负")
    data = _example()
    source = Path(__file__).resolve().parents[1] / "tests/models/t0.8_10.path"
    plan = example_plan(source.read_text(encoding="utf-8"))
    history = [Batch(context=data["context"], cap=data["cap"],
                     attempts=data["attempts_per_seed"], **row) for row in data["batches"]]
    # 13 为额外探索位置，22 用于演示会锁住旧冲突的前缀。
    result = choose_rollback((*plan.candidates, 13, 22), history, context=data["context"],
                             cap=data["cap"], max_keep=plan.max_keep, objective=args.objective,
                             remaining_tokens=args.remaining_tokens)
    scores = [dict(asdict(r), rate=r.rate, mean_tokens=r.mean_tokens, per_1000=r.per_1000)
              for r in result.ranking]
    print(json.dumps(dict(asdict(result), ranking=scores, objective=args.objective,
                          max_keep=plan.max_keep, context=data["context"]), indent=2))


if __name__ == "__main__":
    main()
