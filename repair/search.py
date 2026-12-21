"""Local proposals on copies of a decoded BrickNet car. Never accepts a vehicle."""

from dataclasses import asdict, dataclass, field
from itertools import combinations, product, zip_longest
from math import prod

import bricknet as bn
from decision import mechanical_features as features
from decision import mechanical_probes as probes
from decision.contract import CODES, require, stage_summary, uncertainty
from decision.repair_rules import diagnose
from decision.repairability import (
    Edit,
    RepairStudy,
    _apply,
    _stud_edits,
    _Unavailable,
    minimum_cover,
)
from verifier import verify
from verifier.topology import parse_model


def contact_category(tyres, guards, rims):
    if tyres == 2:
        return "A4a"
    if guards:
        return "A4b" if tyres else "A4c"
    if rims == 2:
        return "A4e"
    return "A4f" if tyres else "A4d"


def describe(report):
    """Assign mechanical roles using actual bidirectional connections, not step parity."""
    diag = diagnose(report)
    for item in diag["pending"]:
        item["category"] = uncertainty(item["status"], item["reason"])
    catalog = bn.load_catalog()
    names = [
        catalog.id_to_name[catalog.stem_to_id[s]] if s in catalog.stem_to_id else ""
        for s in report.get("parts", ())
    ]
    wheels, unresolved = features.wheel_sets(names, report.get("connections", ()))
    rims = {i for i, name in enumerate(names) if name.startswith("wheel rim ") and "tyre" not in name}
    for f in diag["findings"]:
        code, path = f["code"], f["sources"][0]
        if code in ("STATIC_COLLISION", "INITIAL_INTERFERENCE"):
            f["category"] = contact_category(
                len(f["tyres"]), len(f["guards"]), len(rims.intersection(f["parts"]))
            )
        elif code in CODES:
            f["category"] = CODES[code]
        elif ".axial" in path:
            f["category"] = "C4"
        else:
            f["category"] = {
                "DUPLICATE": "A3",
                "NO_IDENTIFIED_PIVOT": "C1",
                "ROTATION_BLOCKED": "C3",
                "SUPPORT_LOST": "C4",
            }.get(
                code,
                {"checks.parse": "A1", "checks.connectivity": "A2", "checks.wheel_count": "B1"}.get(
                    path, "UNLOCATED"
                ),
            )
    diag.update(wheels=[{"rim": r, "tyre": t, "support": s} for r, t, s in wheels], unresolved=unresolved)
    return diag


def _external_contacts(diag, reported, native):
    """Use the active snapshot to locate the fault. The local check still only screens proposals."""
    names = bn.load_catalog()
    labels = [
        names.id_to_name[names.stem_to_id[stem]] if stem in names.stem_to_id else ""
        for stem in native.get("parts", ())
    ]
    tyres = {x["tyre"] for x in diag["wheels"]}
    found = []
    for item in reported:
        kind = item["category"]
        if kind not in ("A3", "A4", "C3") or len(item["parts"]) != 2:
            continue
        a, b = pair = sorted(item["parts"])
        require(0 <= a < b < len(labels), "无效外部碰撞对")
        guards = [j for j in pair if labels[j].startswith("car mudguard ")]
        rims = [j for j in pair if labels[j].startswith("wheel rim ") and "tyre" not in labels[j]]
        paired = sorted(tyres.intersection(pair))
        if kind == "A4":
            kind = contact_category(len(paired), len(guards), len(rims))
        found.append(
            {
                "category": kind,
                "parts": pair,
                "sources": item["sources"],
                "guards": guards,
                "tyres": paired,
                "code": item["sources"][0]["code"],
            }
        )
    return found


@dataclass
class Solution:
    text: str
    ldr: str
    report: dict
    metrics: dict


def _rank(solution):
    """Practical tie-breaks, conditional on passing the same real recheck."""
    m = solution.metrics
    gap = m["min_gap_ldu"]
    return (
        len(m["pending"]),
        -m["rotation_pass"],
        not m["matched"],
        gap is None or gap <= 0,
        m["stud_loss"],
        m["removed"],
        m["yaw_changes"],
        len(m["touched"]),
        m["changes"],
        -m["prefix"],
        m["peak_rotation_ldu"] if m["peak_rotation_ldu"] is not None else float("inf"),
        m["max_depth_ldu"],
        m["trial"],
    )


@dataclass
class Search:
    original: str
    findings: list
    routes: dict = field(default_factory=dict)
    excluded: dict = field(default_factory=dict)
    trials: list = field(default_factory=list)
    solutions: list = field(default_factory=list)
    stop_reason: str = "EXHAUSTED"

    @property
    def complete(self):
        return self.stop_reason == "EXHAUSTED" and all(x["done"] for x in self.routes.values())

    def picks(self):
        if not self.solutions:
            return {}
        ordered = sorted(self.solutions, key=_rank)
        choices = {"preferred": ordered[0]}
        unchanged = [s for s in ordered if s.metrics["original_tyres"]]
        if unchanged:
            choices["original_tyres"] = unchanged[0]
        choices["minimal_change"] = min(
            ordered,
            key=lambda s: (
                len(s.metrics["touched"]),
                s.metrics["changes"],
                not s.metrics["matched"],
                -s.metrics["prefix"],
                _rank(s),
            ),
        )
        return choices

    def shortlist(self):
        """Present distinct designs once, keeping all other screened trials available."""
        seen = set()
        for s in self.picks().values():
            if s.metrics["trial"] not in seen:
                seen.add(s.metrics["trial"])
                yield s

    def summary(self):
        return {
            "complete": self.complete,
            "stop_reason": self.stop_reason,
            "findings": self.findings,
            "routes": self.routes,
            "excluded": self.excluded,
            "trials": self.trials,
            "solutions": [s.metrics for s in self.solutions],
            "picks": {label: s.metrics["trial"] for label, s in self.picks().items()},
        }


def _routes(study, diag, protected, removable, keep_tyres, result):
    contacts = [
        f
        for f in diag["findings"]
        if f["category"].startswith("A4") or (f["category"] == "C3" and "parts" in f)
    ]
    pairs = [tuple(f["parts"]) for f in contacts]
    guards = {i for f in contacts for i in f.get("guards", [])}
    require(
        not protected & removable and removable <= (guards & study.leaves) - study.wheel_parts,
        "只允许移除参与干涉、未受保护且处在树末端的挡泥板",
    )
    if not contacts:
        return {}
    hit = {i for pair in pairs for i in pair}
    tyres = {x["tyre"] for x in diag["wheels"] if x["tyre"] in hit}
    supports = {
        x["support"]
        for x in diag["wheels"]
        if x["support"] is not None and (x["rim"] in hit or x["tyre"] in hit)
    }
    obstacles = (hit & study.leaves & study.studs) - guards - study.wheel_parts - supports
    subjects = {
        "REPLACE_TYRE": tyres & set(study.tyres) if not keep_tyres else set(),
        "MOVE_SUPPORT": supports & study.studs,
        "MOVE_GUARD": guards & study.studs,
        "REMOVE_GUARD": removable,
        "MOVE_OBSTACLE": obstacles,
    }
    routes = {}
    for name, items in subjects.items():
        ids = sorted(i for i in items if study.desc[i].isdisjoint(protected))
        if not ids:
            result.excluded[name] = "NO_ALLOWED_EDIT"
            continue
        if any(not any((a in study.desc[i]) != (b in study.desc[i]) for i in ids) for a, b in pairs):
            result.excluded[name] = "INCOMPLETE_COVERAGE"
            continue
        if name == "REPLACE_TYRE":
            choices = [study.tyres[i] for i in ids]
        elif name == "REMOVE_GUARD":
            choices = [(Edit(i, "delete", None),) for i in ids]
        else:
            choices = [_stud_edits(study.tree, i) for i in ids]
        if not any(choices):
            result.excluded[name] = "NO_ALTERNATIVE"
            continue
        # Do not allocate the Cartesian product. A large space remains explicitly bounded.
        result.routes[name] = {
            "steps": ids,
            "space": prod(len(c) + 1 for c in choices) - 1,
            "tried": 0,
            "pruned": 0,
            "screened": 0,
            "done": False,
        }
        routes[name] = choices
    return routes


def _options(study, choices):
    """Yield one trial and receive its static conflicts, expressed in original indices.

    For two disjoint moved subtrees a conflict entirely outside the other subtree
    survives every choice of that subtree. No tyre, motion or unknown test is
    used to infer a pass. Verify every surviving combination from scratch.
    """
    if len(choices) == 2 and all(c and c[0].kind == "stud" for c in choices):
        domains = [study.desc[c[0].step] for c in choices]
        if domains[0].isdisjoint(domains[1]):
            retained = [[], []]
            for pair in zip_longest(*choices):
                for i, option in enumerate(pair):
                    if option is None:
                        continue
                    conflicts = yield (option,)
                    if all(a in domains[1 - i] or b in domains[1 - i] for a, b in conflicts):
                        # Test compatible pairs as soon as both sides have a
                        # survivor. A strict budget would otherwise see only
                        # individual edits that cannot fix both sides.
                        for other in retained[1 - i]:
                            yield (option, other) if i == 0 else (other, option)
                        retained[i].append(option)
            return
    # A small budget still sees low-edit possibilities on both routes.
    for n in range(1, len(choices) + 1):
        for groups in combinations(choices, n):
            # The caller sends conflicts after every trial. itertools.product has no send().
            for edits in product(*groups):  # noqa: UP028
                yield edits


def _supports(wheels, report, alive):
    return {alive[x["part"]]: x["stud_links"] for x in features._support_info(wheels, report["connections"])}


def _expanded(study, pairs, keep_tyres, protected, stats):
    """Bounded fallback after dedicated routes. Handle a new conflict on the second edit."""
    steps = {
        j
        for j in study.studs | (set() if keep_tyres else set(study.tyres))
        if study.desc[j].isdisjoint(protected)
    }
    lower = minimum_cover(
        [{j for j in steps if (a in study.desc[j]) != (b in study.desc[j])} for a, b in pairs]
    )
    stats.update(steps=sorted(steps), lower_bound=lower)
    if lower is None or lower > 2:
        stats.update(space=0, blocked="INVARIANT_CONFLICT" if lower is None else "EDIT_LIMIT")
        return
    choices = {j: _stud_edits(study.tree, j) if j in study.studs else study.tyres[j] for j in sorted(steps)}
    counts = [len(v) for v in choices.values()]
    stats.update(space=sum(counts) + sum(a * b for a, b in combinations(counts, 2)))

    def visit(edits, remaining, conflicts, depth):
        demands = [{j for j in remaining if (a in study.desc[j]) != (b in study.desc[j])} for a, b in conflicts]
        lower = minimum_cover(demands)
        if lower is None or lower > depth:
            return
        branch = min(demands, key=lambda g: (len(g), sorted(g))) if demands else remaining
        for j in sorted(branch, key=lambda i: (i not in study.tyres, i)):
            if lower == depth and minimum_cover([g for g in demands if j not in g]) > depth - 1:
                continue
            for option in choices[j]:
                actions = tuple(sorted((*edits, option), key=lambda e: e.step))
                bad = yield actions
                if depth > 1:
                    # Some original intersections may disappear and new ones may emerge.
                    yield from visit(actions, remaining - {j}, bad, depth - 1)

    for depth in (1, 2):
        yield from visit((), steps, pairs, depth)


def _metrics(study, before, new, alive, report, wheels, links, row):
    ldr = bn.graph_to_ldr(bn.tree_to_graph(new))
    g, _ = parse_model(ldr)
    geometry = [features._geometry(g, t) for _, t, _ in wheels]
    lanes = [features.spacing(a, b) for a, b in combinations(geometry, 2) if a and b]
    gaps = [lane["gap_ldu"] for lane in lanes if lane is not None]
    targets = [j for j in report["joints"] if j["target"]]
    rotations = [j["rotation"] for j in targets]
    passed = {i for j in targets if j["rotation"]["status"] == "PASS" for i in j["wheels"]}
    old_lines = study.ldr.splitlines()
    touched = set(range(study.n)) - set(alive)
    touched.update(i for i, line in zip(alive, ldr.splitlines(), strict=True) if old_lines[i] != line)
    tyres = [report["parts"][t] for _, t, _ in wheels]
    matched = all(s is not None for _, _, s in wheels) and all(
        report["parts"][t1] == report["parts"][t2]
        for (_, t1, s1), (_, t2, s2) in combinations(wheels, 2)
        if s1 == s2
    )
    return {
        "trial": row["trial"],
        "route": row["route"],
        "actions": row["actions"],
        "touched": sorted(touched),
        "changes": len(row["actions"]),
        "removed": study.n - len(alive),
        "prefix": probes.common_prefix(study.tree, new),
        "mapping": list(alive),
        "tyres": tyres,
        "original_tyres": not any(e["kind"] == "tyre" for e in row["actions"]),
        "matched": matched,
        "stud_links": links,
        "stud_loss": sum(max(0, n - links.get(i, 0)) for i, n in before.items()),
        "yaw_changes": sum(
            e["kind"] == "stud" and study.tree.edges[e["step"] - 1].yaw != e["new"][2] for e in row["actions"]
        ),
        "min_gap_ldu": min(gaps) if gaps and all(geometry) else None,
        "max_depth_ldu": probes.static(new)["max_depth_ldu"],
        "rotation_pass": len(passed),
        "peak_rotation_ldu": max((r["max_depth_ldu"] for r in rotations if "max_depth_ldu" in r), default=None),
        "status": report["status"],
        "pending": stage_summary(report)["pending"],
    }


def _check(study, before, previous, new, alive, row, min_studs):
    text, ldr = probes._decode(new)
    report = verify(ldr, required_wheels=4)
    checks = report["checks"]
    row["reverified"] = True
    row["status"] = report["status"]
    if checks.get("static_collision", {}).get("missing_meshes"):
        raise _Unavailable
    catalog = bn.load_catalog()
    wheels, unpaired = features.wheel_sets(
        [catalog.id_to_name[p.part_id] for p in new.parts], report.get("connections", ())
    )
    if (
        report["status"] == "FAIL"
        or len(wheels) != 4
        or unpaired
        or any(
            checks.get(k, {}).get("status") != "PASS"
            for k in ("parse", "connectivity", "duplicates", "static_collision", "wheel_count")
        )
        or any(
            v["status"] == "PASS" and checks.get(k, {}).get("status") != "PASS"
            for k, v in previous["checks"].items()
        )
    ):
        row["reason"] = "RECHECK_FAILED"
        return None
    prior, current = stage_summary(previous)["states"], stage_summary(report)["states"]
    if any(status == "PASS" and current.get(k) != "PASS" for k, status in prior.items()):
        row["reason"] = "REGRESSION"
        return None
    links = _supports(wheels, report, alive)
    if min_studs and any(links.get(i, 0) < n for i, n in before.items()):
        row["reason"] = "STUD_LOSS"
        return None
    metrics = _metrics(study, before, new, alive, report, wheels, links, row)
    row.update(screen=True, reason="SCREENED")
    return Solution(text, ldr, report, metrics)


def search(
    text,
    *,
    budget=500,
    protected=(),
    removable=(),
    keep_tyres=False,
    min_studs=False,
    expand=True,
    expired=lambda: False,
    reserve_check=lambda: True,
    baseline=None,
    external_findings=None,
):
    """Round-robin until both routes finish, an explicit budget, or missing data."""
    require(type(budget) is int and budget >= 0, "试装预算应为非负整数")
    require(all(type(v) is bool for v in (keep_tyres, min_studs, expand)), "无效试装参数")
    study = RepairStudy(text)
    protected, removable = tuple(protected), tuple(removable)
    require(all(type(i) is int and 0 <= i < study.n for i in protected + removable), "零件编号无效")
    if baseline is None:
        native = verify(study.ldr, required_wheels=4)
    else:
        ldr, native = baseline
        require(ldr == study.ldr and native["config"] == study._defaults, "基线装配或容差不匹配")
    diag = describe(native)
    if external_findings is not None:
        diag["findings"] = _external_contacts(diag, external_findings, native)
    result = Search(study.ldr, diag["findings"])
    if native["checks"]["parse"]["status"] != "PASS" or native["checks"]["static_collision"]["missing_meshes"]:
        result.stop_reason = "MISSING_MESH"
        return result
    if diag["unresolved"] or len(diag["wheels"]) != 4:
        result.stop_reason = "WHEEL_MAPPING"
        return result
    if min_studs and any(w["support"] is None for w in diag["wheels"]):
        result.stop_reason = "SUPPORT_MAPPING"
        return result
    original = {
        tuple(f["parts"]) for f in diag["findings"] if f["category"].startswith("A4") or f["category"] == "A3"
    }
    if any(f["category"] == "A3" for f in diag["findings"]):
        # Preserve the original instance and its descendants. Never silently delete a duplicate.
        require(not removable, "存在重复件时不允许删除其他实例")
        options = {}
    else:
        options = _routes(study, diag, set(protected), set(removable), keep_tyres, result)
    if not options and not (expand and original):
        result.stop_reason = "NO_APPLICABLE_ROUTE"
        return result
    wheels = [(x["rim"], x["tyre"], x["support"]) for x in diag["wheels"]]
    before = _supports(wheels, native, range(study.n))
    active = {name: _options(study, choices) for name, choices in options.items()}
    previous, visited, reused = {}, {}, set()
    while True:
        if not active:
            if result.solutions or not (expand and original) or "EXPAND" in result.routes:
                break
            stats = {"tried": 0, "pruned": 0, "screened": 0, "done": False, "reused": 0}
            result.routes["EXPAND"] = stats
            active["EXPAND"] = _expanded(study, original, keep_tyres, set(protected), stats)
        if expired():
            result.stop_reason = "TIME_BUDGET"
            return result
        for name, stream in list(active.items()):
            stats = result.routes[name]
            try:
                edits = stream.send(previous.get(name))
            except StopIteration:
                stats.update(done=True, pruned=stats["space"] - stats["tried"] - stats.get("reused", 0))
                del active[name]
                continue
            if edits in visited:
                if name == "EXPAND" and visited[edits][0] != name:
                    reused.add(edits)
                    stats["reused"] = len(reused)
                previous[name] = visited[edits][1]
                continue
            if expired() or len(result.trials) >= budget:
                result.stop_reason = "TRIAL_BUDGET" if len(result.trials) >= budget else "TIME_BUDGET"
                return result
            actions = [dict(asdict(e), new=list(e.new) if e.kind == "stud" else e.new) for e in edits]
            row = {
                "trial": len(result.trials) + 1,
                "route": name,
                "actions": actions,
                "screen": False,
                "reverified": False,
                "reason": "STATIC_CONFLICT",
            }
            result.trials.append(row)
            stats["tried"] += 1
            try:
                new, alive = _apply(study.tree, edits)
                conflicts = set(study._conflicts(new, alive, study._defaults["static_tolerance_ldu"]))
                previous[name] = conflicts
                visited[edits] = (name, conflicts)
                row.update(
                    remaining=list(map(list, sorted(original & conflicts))),
                    introduced=list(map(list, sorted(conflicts - original))),
                )
                if external_findings is not None and any(
                    not any((a in study.desc[e.step]) != (b in study.desc[e.step]) for e in edits)
                    for a, b in (f["parts"] for f in diag["findings"])
                ):
                    row["reason"] = "UNCHANGED_EXTERNAL_PAIR"
                    continue
                if not conflicts:
                    if not reserve_check():
                        row["reason"] = result.stop_reason = "CHECK_BUDGET"
                        return result
                    solution = _check(study, before, native, new, alive, row, min_studs)
                    if solution:
                        result.solutions.append(solution)
                        stats["screened"] += 1
                        if name == "EXPAND":
                            result.stop_reason = "EXPANDED_WITNESS"
                            return result
            except (FileNotFoundError, _Unavailable):
                row["reason"] = result.stop_reason = "MISSING_MESH"
                return result
    return result
