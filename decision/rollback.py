"""根据当前装配的静态冲突，计算 BrickNet 续写时的前缀上限。"""

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import bricknet as bn


@dataclass(frozen=True)
class StaticPlan:
    """pairs 用生成步骤编号。candidates 是可比较的位置，未按收益排序。"""

    max_keep: int
    pairs: tuple[tuple[int, int], ...]
    candidates: tuple[int, ...]
    part_count: int
    _text: str = field(repr=False)

    def locked(self, keep: int) -> tuple[tuple[int, int], ...]:
        """返回两端均处于保留区的已知冲突。"""
        if type(keep) is not int or not 0 <= keep <= self.part_count:
            raise ValueError("保留件数超出该装配范围")
        return tuple((a, b) for a, b in self.pairs if b < keep)

    def prefix(self, keep: int) -> str:
        """保留完整动作和最后的换行，可直接拼接续写文本。"""
        if type(keep) is not int or not 1 <= keep <= self.max_keep:
            raise ValueError(f"回滚保留件数应在 1 到 {self.max_keep} 之间")
        # 首件独占一行，以后每件占零件行和连接行。
        return "".join(self._text.splitlines(keepends=True)[:2 * keep - 1])


def _align(tree, ldr, models, step_by_part):
    n = len(tree.parts)
    steps = tuple(range(n) if step_by_part is None else step_by_part)
    if any(type(i) is not int for i in steps) or sorted(steps) != list(range(n)):
        raise ValueError("零件到生成步骤的映射必须一一对应")
    expected = bn.graph_to_ldr(bn.tree_to_graph(tree)).splitlines()
    rows = []
    for line in ldr.splitlines():
        fields = line.split()
        if not fields or fields[0] == "0":
            continue
        rows.append(" ".join(fields))
    if rows != [expected[i] for i in steps]:
        raise ValueError("当前装配与生成序列的零件、位姿或顺序不一致")
    if models != [row.split()[-1].removesuffix(".dat") for row in rows]:
        raise ValueError("报告中的型号顺序与当前装配不一致")
    return steps


def _confirmed_pairs(checks, steps):
    pairs = set()
    for name, key in (("static_collision", "collisions"), ("duplicates", "pairs")):
        check = checks.get(name, {})
        if not isinstance(check, dict) or check.get("status") not in ("PASS", "FAIL", "UNKNOWN", "SKIPPED"):
            raise ValueError(f"{name} 的检查结果缺失或无效")
        entries = check.get(key, [])
        if not isinstance(entries, list) or bool(entries) != (check["status"] == "FAIL"):
            raise ValueError(f"{name} 的失败状态与零件对不一致")
        for entry in entries:
            ids = entry.get("parts") if isinstance(entry, dict) else entry
            if (not isinstance(ids, (list, tuple)) or len(ids) != 2
                    or any(type(i) is not int or not 0 <= i < len(steps) for i in ids)
                    or ids[0] == ids[1]):
                raise ValueError(f"{name} 的零件对无效")
            pairs.add(tuple(sorted(steps[i] for i in ids)))
    return tuple(sorted(pairs))


def static_plan(text: str, ldr: str, report: dict, *,
                step_by_part: Sequence[int] | None = None) -> StaticPlan | None:
    """输入须属于同一次有效请求。调用方负责核对版本、请求和检查配置。

    只使用阶段一报告中已确认的静态穿插和重复放置。没有这两类证据时返回
    None，不代表候选合格。step_by_part[i] 为第 i 个 LDraw 实例的生成步骤。
    """
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError(f"生成序列不完整或不合法，{parsed.error}")
    tree = parsed.tree
    checks = report.get("checks")
    parse = checks.get("parse") if isinstance(checks, dict) else None
    if not isinstance(parse, dict) or parse.get("status") != "PASS" or parse.get("parts") != len(tree.parts):
        raise ValueError("需要解析通过且件数一致的阶段一报告")
    steps = _align(tree, ldr, report.get("parts"), step_by_part)
    pairs = _confirmed_pairs(checks, steps)
    if not pairs:
        return None
    # 两端第一次同时出现的动作是编号较大的那一步。所有冲突中取最早者。
    keep = min(b for _, b in pairs)
    parent = tree.edges[keep - 1].parent
    grandparent = tree.edges[parent - 1].parent if parent else 0
    # 允许在连接处放宽范围。根节点为 0，重写根节点属于整车重采样。
    candidates = tuple(dict.fromkeys(k for k in (keep, keep - 1, parent, grandparent) if k > 0))
    return StaticPlan(keep, pairs, candidates, len(steps), text)


def main(argv=None):
    """直接从原始序列复验。坏序列仅诊断已读部分，不给整车结论。"""
    from verifier import verify

    parser = argparse.ArgumentParser(description="检查一条 BrickNet 生成序列的静态回滚边界")
    parser.add_argument("sequence", type=Path, help="单条原始 path 文本")
    parser.add_argument("--inspect", nargs="+", type=int, default=[], help="检查各保留件数下会留下的冲突")
    args = parser.parse_args(argv)
    text = args.sequence.read_text(encoding="utf-8-sig")
    if text and not text.endswith("\n"):
        text += "\n"  # 与上游 score_text 的文件末尾处理一致
    parsed = bn.parse_sample(text)
    count = len(parsed.tree.parts)
    if any(k < 0 or k > count for k in args.inspect):
        parser.error(f"保留件数应在 0 到 {count} 之间")
    plan = None
    stage = None
    if count:
        valid = "".join(text.splitlines(keepends=True)[:2 * count - 1])
        ldr = bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))
        report = verify(ldr, required_wheels=4)
        plan = static_plan(valid, ldr, report)
        if not parsed.error:
            stage = report["status"]
    invalid = count if parsed.error else None
    print(json.dumps(dict(
        parsed_parts=count,
        invalid_step=invalid,
        stage_one=stage,
        max_keep=plan.max_keep if plan else invalid,
        candidates=plan.candidates if plan else [invalid] if invalid else [],
        locked={k: plan.locked(k) if plan else [] for k in args.inspect},
    ), indent=2))


if __name__ == "__main__":
    main()
