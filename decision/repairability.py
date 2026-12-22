"""给定装配前缀和允许的局部操作，计算通过四轮静态初筛的最少编辑处数。"""
import argparse
from dataclasses import asdict, dataclass
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import bricknet as bn
from bricknet.collision import penetration
import numpy as np
from verifier import inspect_assembly, load_config
from verifier.topology import parse_model

from . import mechanical_probes as probes


def minimum_cover(groups):
    """每个集合列出能改变一对故障相对几何的编辑位置。精确求最小击中集的大小。"""
    constraints = {frozenset(g) for g in groups}
    if not all(constraints):
        return None
    # 击中一个小集合也会击中它的超集。
    minimal = frozenset(g for g in constraints if not any(h < g for h in constraints))

    @lru_cache(maxsize=None)
    def visit(pending):
        if not pending:
            return 0
        first = min(pending, key=lambda x: (len(x), sorted(x)))
        return 1 + min(visit(frozenset(g for g in pending if j not in g)) for j in first)

    return visit(minimal)


@dataclass(frozen=True)
class Edit:
    step: int
    kind: str
    new: tuple[int, int, int] | str | None


@dataclass(frozen=True)
class Witness:
    actions: tuple[Edit, ...]
    touched: tuple[int, ...]                # 以原始装配索引记录删除、替换或位姿变化
    prefix: int
    support_change: tuple[tuple[int, int, int], ...]
    max_depth: float                        # 全车最大网格穿入，含允许的小穿入
    rotation_pass: int
    mechanism: str
    text: str


@dataclass(frozen=True)
class RepairResult:
    status: str
    lower_bound: int | None                 # 只按原故障计算的覆盖下限
    minimum: int | None                     # 未证实最小值时留空
    trials: int
    uncovered: tuple[tuple[int, int], ...]
    witness: Witness | None
    reason: str

    @property
    def feasible(self):
        if self.witness is not None:
            return True
        return None if self.status == "unknown" else False

    def summary(self):
        result = asdict(self)
        result["feasible"] = self.feasible
        if self.witness:
            del result["witness"]["text"]
        return result


@lru_cache(maxsize=512)
def _stud_choices(parent, child, parent_sub, child_sub, phase=0):
    """在父件坐标系中去重，去掉完全相同的相对位姿。"""
    e = bn.StudEdge(0, 1, parent_sub, child_sub, 0, 0, phase)
    tiny = bn.Tree((parent, child), (e,))
    choices = {}
    for op in probes.stud_options(tiny, 1):
        new = probes.stud_move(tiny, 1, op)
        choices[_pose(new)] = op
    return choices


def _pose(tree):
    return tuple(map(float, bn.graph_to_ldr(bn.tree_to_graph(tree)).splitlines()[1].split()[2:14]))


def _stud_edits(tree, i):
    e = tree.edges[i-1]
    p, c = tree.parts[e.parent], tree.parts[i]
    options = _stud_choices(p, c, e.parent_sub, e.child_sub, e.yaw % 90)
    tiny = bn.Tree((p, c), (bn.StudEdge(0, 1, e.parent_sub, e.child_sub, e.parent_conn,
                                       e.child_conn, e.yaw),))
    old = _pose(tiny)
    if old not in options:
        raise ValueError("原位姿不属于当前凸点安装空间")
    # 优先保持朝向的平移，排序不参与下限计算。
    choices = [q for key, q in options.items() if key != old]
    choices.sort(key=lambda q: (q[2] != e.yaw, q))
    return tuple(Edit(i, "stud", q) for q in choices)


def _apply(tree, edits):
    """始终按原编号编辑，最后一起删除允许的原叶节点。"""
    tyres = {e.step: e.new for e in edits if e.kind == "tyre"}
    deleted = {e.step for e in edits if e.kind == "delete"}
    new = probes.retyre(tree, tyres) if tyres else tree
    for e in edits:
        if e.kind == "stud":
            new = probes.stud_move(new, e.step, e.new)
    alive = tuple(i for i in range(len(tree.parts)) if i not in deleted)
    return (probes.remove_leaves(new, deleted) if deleted else new), alive


def _indices(values, n):
    raw = tuple(values)
    if any(type(i) is not int or i <= 0 or i >= n for i in raw):
        raise ValueError("编辑位置需为非根的有效原始编号")
    return frozenset(raw)


def _depth(a, b):
    return penetration(a[0], np.frombuffer(a[1]).reshape(4, 4), b[0], np.frombuffer(b[1]).reshape(4, 4))


def support_possible(graph, alive, counts):
    """只按旧支座的实际凸点连接数做必要条件检查，保留的方案仍须运行完整验证。"""
    links = {i: set() for i in counts}
    for e in graph.edges:
        if str(e["family"]) != "stud":
            continue
        a, b = alive[int(e["a"])], alive[int(e["b"])]
        pair = tuple(sorted(((a, int(e["a_conn"])), (b, int(e["b_conn"])))))
        if a in links:
            links[a].add(pair)
        if b in links:
            links[b].add(pair)
    return all(len(links[i]) >= n for i, n in counts.items())


def _admissible(before, after):
    if before["static_collision"] == "FAIL":
        return probes.screen(before, after)
    # 可用于已经通过的原车及只存在重复放置的输入。
    status = after["checks"]
    return (all(status.get(k) == "PASS" for k in ("parse", "connectivity", "duplicates",
                                                "static_collision", "wheel_count"))
            and len(after["wheels"]) == 4 and not after["unresolved"]
            and "FAIL" not in status.values()
            and all(v != "PASS" or status.get(k) == "PASS" for k, v in before.items()))


class _Limit(Exception):
    pass


class _Unavailable(Exception):
    pass


class RepairStudy:
    """同一原车可评估多个切点。所有结果只适用于指定的动作、静态阈值和编辑上限。"""

    def __init__(self, text):
        parsed = bn.parse_sample(text)
        if parsed.error:
            raise ValueError("装配解析失败 " + str(parsed.error))
        self.tree = parsed.tree
        self.n = len(self.tree.parts)
        self.text, self.ldr = probes._decode(self.tree)
        self.desc = [{i} for i in range(self.n)]
        self.leaves = set(range(1, self.n))
        self.tyres = {}
        self.studs = set()
        self._choices = {}
        self._originals = {}
        self._depth = lru_cache(maxsize=60000)(_depth)
        self._defaults = load_config()
        catalog = bn.load_catalog()
        self.wheel_parts = set()
        for i, part in enumerate(self.tree.parts):
            name = catalog.id_to_name[part.part_id]
            if name.startswith(("wheel ", "tyre ")):
                self.wheel_parts.add(i)
        for j in range(self.n-1, 0, -1):
            e = self.tree.edges[j-1]
            if e.child != j or not 0 <= e.parent < j:
                raise ValueError("装配树必须按父件先于子件排序")
            self.desc[e.parent].update(self.desc[j])
            self.leaves.discard(e.parent)
            if isinstance(e, bn.StudEdge):
                self.studs.add(j)
            elif isinstance(e, bn.FixedEdge) and j in self.leaves:
                try:
                    stems = probes.tyre_options(self.tree, j)
                except ValueError:
                    continue
                original = catalog.id_to_stem[self.tree.parts[j].part_id]
                others = tuple(Edit(j, "tyre", s) for s in stems if s != original)
                if others:
                    self.tyres[j] = others

    def _report(self, text, tau):
        if tau == self._defaults["static_tolerance_ldu"]:
            return probes.analyze(text, [])
        with TemporaryDirectory() as directory:
            config = Path(directory)/"threshold.yaml"
            config.write_text(f"static_tolerance_ldu: {tau}\n", encoding="utf-8")
            return probes.analyze(text, [], config=config)

    def original(self, tau):
        if tau not in self._originals:
            self._originals[tau] = self._report(self.text, tau)
        return self._originals[tau]

    def _conflicts(self, tree, alive, tau):
        """和 verifier.topology 相同的位姿、碰撞阈值与重复条件，只缓存完全一致的零件对。"""
        g, _ = parse_model(bn.graph_to_ldr(bn.tree_to_graph(tree)))
        if g is None:
            raise _Unavailable
        keys = [(pid, mat.astype(float, copy=False).tobytes())
                for pid, mat in zip(g.part_ids, g.transforms, strict=True)]
        cfg = dict(self._defaults, static_tolerance_ldu=tau)
        checks = inspect_assembly(g, cfg, 4, depth_at=lambda i, j: self._depth(keys[i], keys[j])).checks
        static = checks["static_collision"]
        if static["missing_meshes"]:
            raise _Unavailable
        pairs = {tuple(h["parts"]) for h in static["collisions"]}
        pairs.update(map(tuple, checks["duplicates"]["pairs"]))
        return tuple((alive[i], alive[j]) for i, j in sorted(pairs))

    def _witness(self, edits, keep, tau, before, min_studs):
        new, alive = _apply(self.tree, edits)
        text, ldr = probes._decode(new)
        old_support = {s["part"]: s["stud_links"] for s in before["supports"]}
        if min_studs and edits:
            g, _ = parse_model(ldr)
            if g is None:
                raise _Unavailable
            if not support_possible(g, alive, old_support):
                return None
        prefix = probes.common_prefix(self.tree, new)
        if prefix < keep:
            raise ValueError("修改触及保留区")
        report = self._report(text, tau) if edits else before
        if report["missing_meshes"]:
            raise _Unavailable
        if not _admissible(before["checks"], report):
            return None
        new_support = {alive[s["part"]]: s["stud_links"] for s in report["supports"]}
        if min_studs and (any(w["support"] is None for d in (before, report) for w in d["wheels"])
                          or len(before["wheels"]) != 4):
            raise _Unavailable
        changes = tuple((j, old_support[j], new_support.get(j, 0)) for j in sorted(old_support)
                        if old_support[j] != new_support.get(j, 0))
        if min_studs and (old_support.keys() != new_support.keys()
                          or any(new < old for _, old, new in changes)):
            return None
        old_lines = self.ldr.splitlines()
        new_lines = ldr.splitlines()
        touched = set(range(self.n)) - set(alive)
        touched.update(i for j, i in enumerate(alive) if old_lines[i] != new_lines[j])
        return Witness(edits, tuple(sorted(touched)), prefix, changes, probes.static(new)["max_depth_ldu"],
                       report["rotation_pass"], report["mechanism"], text)

    def solve(self, keep, *, max_edits=2, moves=True, tyres=True, delete=(), allowed=None,
              tolerance=None, min_studs=False, budget=5000):
        """最少变更处数。budget 限制不同非空方案复验数，None 表示不限，绝不修改原车。"""
        tau = self._defaults["static_tolerance_ldu"] if tolerance is None else tolerance
        if (type(keep) is not int or not 0 < keep < self.n or type(max_edits) is not int
                or max_edits < 0 or (budget is not None and (type(budget) is not int or budget < 0))
                or type(tau) not in (float, int) or not isfinite(tau) or tau < 0
                or any(type(b) is not bool for b in (moves, tyres, min_studs))):
            raise ValueError("切点、编辑上限、容差、开关或预算无效")
        valid = _indices(allowed, self.n) if allowed is not None else set(range(1, self.n))
        deletions = _indices(delete, self.n)
        if not deletions <= self.leaves - self.wheel_parts:
            raise ValueError("仅可授权移除原车的非车轮叶节点")
        options = valid.intersection(range(keep, self.n))
        candidates = options & ((self.studs if moves else set()) |
                                (set(self.tyres) if tyres else set()) | deletions)
        try:
            before = self.original(tau)
        except FileNotFoundError:
            return RepairResult("unknown", None, None, 0, (), None, "missing_evidence")
        if (before["missing_meshes"] or before["unresolved"] or len(before["wheels"]) != 4
                or (min_studs and any(w["support"] is None for w in before["wheels"]))):
            return RepairResult("unknown", None, None, 0, (), None, "incomplete_source")
        original_faults = tuple(tuple(z["parts"]) for z in before["faults"])
        cache = {}
        seen = set()
        lower = None

        def choices(i):
            acts = (Edit(i, "delete", None),) if i in deletions else ()
            if moves and i in self.studs:
                if i not in self._choices:
                    self._choices[i] = _stud_edits(self.tree, i)
                acts += self._choices[i]
            elif tyres:
                acts += self.tyres.get(i, ())
            return acts

        def groups(faults, remaining):
            return [{j for j in remaining if (a in self.desc[j]) != (b in self.desc[j])}
                    for a, b in faults]

        def evaluate(edits):
            if not edits:
                return original_faults, self._witness((), keep, tau, before, min_studs) if not original_faults else None
            if edits in cache:
                return cache[edits]
            if budget is not None and len(cache) >= budget:
                raise _Limit
            tree, alive = _apply(self.tree, edits)
            bad = self._conflicts(tree, alive, tau)
            witness = None if bad else self._witness(edits, keep, tau, before, min_studs)
            cache[edits] = (bad, witness)
            return bad, witness

        def visit(edits, remaining, depth):
            # 只在同一深度层内跳过已访问的编辑集合。每层都能复用碰撞结果。
            if edits in seen:
                return None
            seen.add(edits)
            faults, witness = evaluate(edits)
            if witness or not depth or not remaining:
                return witness
            demands = groups(faults, remaining)
            bound = minimum_cover(demands)
            if bound is None or bound > depth:
                return None
            # 先固定一对未解冲突。任何最终解都得从这对的可改集合选出至少一处。
            branch = min(demands, key=lambda g: (len(g), sorted(g))) if demands else remaining
            for j in sorted(branch, key=lambda i: (i not in deletions, i not in self.tyres, i)):
                if bound == depth:
                    rest = minimum_cover([g for g in demands if j not in g])
                    if rest > depth-1:
                        continue
                for edit in choices(j):
                    next_edits = tuple(sorted((*edits, edit), key=lambda z: z.step))
                    hit = visit(next_edits, remaining - {j}, depth-1)
                    if hit:
                        return hit
            return None

        try:
            demands = groups(original_faults, candidates)
            lower = minimum_cover(demands)
            if lower is None:
                uncovered = tuple(p for p, g in zip(original_faults, demands) if not g)
                return RepairResult("blocked", None, None, 0, uncovered, None, "invariant_conflict")
            for limit in range(lower, min(max_edits, len(candidates))+1):
                seen.clear()
                witness = visit((), candidates, limit)
                if witness:
                    return RepairResult("found", lower, len(witness.actions), len(cache), (), witness, "screen")
            return RepairResult("over_limit", lower, None, len(cache), (), None,
                                "cover_bound" if lower > max_edits else "searched")
        except (_Unavailable, _Limit, FileNotFoundError) as error:
            return RepairResult("unknown", lower, None, len(cache), (), None,
                                "budget" if isinstance(error, _Limit) else "missing_evidence")


def export(folder, label, result, metadata=None):
    """同一组序列、模型与诊断属于一个版本，复用路径时禁止混入其他结果。"""
    if not label or Path(label).name != label or label in (".", ".."):
        raise ValueError("无效文件名")
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    row = dict(metadata or {}, **result.summary())
    files = {".json": json.dumps(row, ensure_ascii=False, indent=2, allow_nan=False)+"\n"}
    if result.witness:
        tree = bn.parse_sample(result.witness.text).tree
        files[".path"] = result.witness.text
        files[".ldr"] = bn.graph_to_ldr(bn.tree_to_graph(tree))
    for ext in (".path", ".ldr", ".json"):
        file = folder / (label+ext)
        if file.exists() and (ext not in files or file.read_text(encoding="utf-8") != files[ext]):
            raise FileExistsError(f"已有其他结果，请用另一目录保存 {file}")
    for ext, text in files.items():
        file = folder / (label+ext)
        if not file.exists():
            with file.open("x", encoding="utf-8") as f:
                f.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--keep", nargs="+", type=int, required=True)
    parser.add_argument("--max-edits", type=int, default=2)
    parser.add_argument("--budget", type=int, default=5000)
    parser.add_argument("--tolerance", type=float)
    parser.add_argument("--min-studs", action="store_true")
    parser.add_argument("--no-moves", action="store_true")
    parser.add_argument("--no-tyres", action="store_true")
    parser.add_argument("--allow-delete", nargs="+", type=int, default=[])
    parser.add_argument("--allowed", nargs="+", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    study = RepairStudy(args.path.read_text(encoding="utf-8-sig"))
    options = dict(max_edits=args.max_edits, moves=not args.no_moves, tyres=not args.no_tyres,
                   delete=args.allow_delete, allowed=args.allowed, tolerance=args.tolerance,
                   min_studs=args.min_studs, budget=args.budget)
    if options["tolerance"] is None:
        options["tolerance"] = study._defaults["static_tolerance_ldu"]
    for k in args.keep:
        r = study.solve(k, **options)
        meta = dict(keep=k, original_sha256=sha256(study.text.encode()).hexdigest(), options=options)
        print(json.dumps(dict(**meta, **r.summary()), ensure_ascii=False, allow_nan=False))
        if args.output:
            export(args.output, f"keep-{k}", r, meta)


if __name__ == "__main__":
    main()
