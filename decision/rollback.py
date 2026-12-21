"""计算 BrickNet 静态前缀上限，按故障提出零件、安装件或模块范围。"""

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import bricknet as bn
import networkx as nx

from .scope import targets


def _prefix(text, keep):
    # 首件独占一行，以后每件占零件行和连接行。
    return "".join(text.splitlines(keepends=True)[:2 * keep - 1])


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
        return _prefix(self._text, keep)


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


def _aligned_evidence(text, ldr, report, step_by_part):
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
    return tree, steps, pairs


def static_plan(text: str, ldr: str, report: dict, *,
                step_by_part: Sequence[int] | None = None) -> StaticPlan | None:
    """输入须属于同一次有效请求。调用方负责核对版本、请求和检查配置。

    只使用阶段一报告中已确认的静态穿插和重复放置。没有这两类证据时返回
    None，不代表候选合格。step_by_part[i] 为第 i 个 LDraw 实例的生成步骤。
    """
    tree, steps, pairs = _aligned_evidence(text, ldr, report, step_by_part)
    if not pairs:
        return None
    # 两端第一次同时出现的动作是编号较大的那一步。所有冲突中取最早者。
    keep = min(b for _, b in pairs)
    parent = tree.edges[keep - 1].parent
    grandparent = tree.edges[parent - 1].parent if parent else 0
    # 允许在连接处放宽范围。根节点为 0，重写根节点属于整车重采样。
    candidates = tuple(dict.fromkeys(k for k in (keep, keep - 1, parent, grandparent) if k > 0))
    return StaticPlan(keep, pairs, candidates, len(steps), text)


@dataclass(frozen=True)
class ScopeOption:
    """parts 与 also_rewritten 是原报告的实例编号，keep 是保留的动作数。"""

    level: str
    reason: str
    parts: tuple[int, ...]
    keep: int
    also_rewritten: tuple[int, ...]
    untouched_static: tuple[tuple[int, int], ...]
    dependent_parts: tuple[int, ...]
    remaining_components: int
    _text: str = field(repr=False)

    @property
    def can_rollback(self):
        """仅表示存在非空可保留前缀。执行能力和预算由调用方另查。"""
        return self.keep > 0

    def prefix(self) -> str:
        if not self.can_rollback:
            raise ValueError("目标包括根节点，不能保留非空前缀")
        return _prefix(self._text, self.keep)

    def as_dict(self):
        """导出决策记录，无需随每个选择复制整条生成序列。"""
        return dict(level=self.level, reason=self.reason, parts=self.parts, keep=self.keep,
                    also_rewritten=self.also_rewritten, untouched_static=self.untouched_static,
                    dependent_parts=self.dependent_parts, remaining_components=self.remaining_components,
                    can_rollback=self.can_rollback)


def scope_options(text: str, ldr: str, report: dict, *,
                  step_by_part: Sequence[int] | None = None) -> list[ScopeOption]:
    """用同一版本的阶段一报告提出试改对象。每条都是待复验的假设，非执行指令。"""
    if not isinstance(report, dict) or any(not isinstance(report.get(k), list)
                                           for k in ("parts", "bodies", "connections", "joints")):
        raise ValueError("需要含零件、刚体、连接和关节的阶段一报告")
    tree, steps, step_pairs = _aligned_evidence(text, ldr, report, step_by_part)
    checks = report["checks"]
    if not {"connectivity", "fixed_fit", "mechanism"} <= checks.keys():
        raise ValueError("缺少阶段一的连通或机械检查")
    if any(not isinstance(check, dict) or check.get("status") not in ("PASS", "FAIL", "UNKNOWN", "SKIPPED")
           for check in checks.values()):
        raise ValueError("检查状态缺失或无效")
    statuses = {check["status"] for check in checks.values()}
    expected = "FAIL" if "FAIL" in statuses else "PASS" if statuses == {"PASS"} else "UNKNOWN"
    if report.get("status") != expected:
        raise ValueError("报告总状态与检查项不一致")
    if expected != "FAIL":
        return []
    order = sorted(range(len(steps)), key=steps.__getitem__)
    cap = min((b for _, b in step_pairs), default=len(steps))
    pairs = [(order[a], order[b]) for a, b in step_pairs]
    proposals = list(targets(report, steps))
    graph = nx.Graph()
    graph.add_nodes_from(order)
    graph.add_edges_from(edge["parts"] for edge in report["connections"])
    options = []
    for level, reason, parts in proposals:
        if not parts or any(type(i) is not int or not 0 <= i < len(steps) for i in parts):
            raise ValueError("故障证据中的零件实例无效")
        keep = min(cap, min(steps[i] for i in parts))
        extra = tuple(i for i in order[keep:] if i not in parts)
        untouched = tuple(pair for pair in pairs if parts.isdisjoint(pair))
        # 生成依赖只用于评估改写一个连接动作的影响。移除后果要用完整连接图检查。
        affected = set(parts)
        for edge in tree.edges:
            if order[edge.parent] in affected:
                affected.add(order[edge.child])
        dependent = tuple(sorted(affected - parts))
        components = nx.number_connected_components(graph.subgraph(set(order) - parts))
        options.append(ScopeOption(level, reason, tuple(sorted(parts)), keep, extra, untouched,
                                   dependent, components, text))
    return sorted(set(options), key=lambda o: (-o.keep, len(o.parts), o.parts, o.level, o.reason))


def main(argv=None):
    """直接从原始序列复验。坏序列仅诊断已读部分，不给整车结论。"""
    from verifier import verify

    parser = argparse.ArgumentParser(description="检查一条 BrickNet 生成序列的静态回滚边界")
    parser.add_argument("sequence", type=Path, help="单条原始 path 文本")
    parser.add_argument("--inspect", nargs="+", type=int, default=[], help="检查各保留件数下会留下的冲突")
    parser.add_argument("--scopes", action="store_true", help="列出候选修改范围和回滚连带重写的零件")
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
        valid = _prefix(text, count)
        ldr = bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))
        report = verify(ldr, required_wheels=4)
        plan = static_plan(valid, ldr, report)
        if not parsed.error:
            stage = report["status"]
    invalid = count if parsed.error else None
    result = dict(
        parsed_parts=count,
        invalid_step=invalid,
        stage_one=stage,
        max_keep=plan.max_keep if plan else invalid,
        candidates=plan.candidates if plan else [invalid] if invalid else [],
        locked={k: plan.locked(k) if plan else [] for k in args.inspect},
    )
    if args.scopes:
        options = [] if parsed.error else scope_options(text, ldr, report)
        result["scopes"] = [o.as_dict() for o in options]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
