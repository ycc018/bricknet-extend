"""从四轮车的原装配和验证报告推导第一件换胎动作，附可重放的试装证据。"""
import argparse
import json
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import bricknet as bn
from verifier import verify
from verifier.topology import DEPTH_EPS_LDU, overlap_limit, parse_model

from . import mechanical_features as features
from . import mechanical_probes as probes
from .repairability import RepairStudy
from .rollback import static_plan


def _trial(tree, k, stem, cfg):
    """换上候选胎，区分当前前缀和原后缀。先取实测深度，再用报告的容差判定。"""
    variant = probes.retyre(tree, {k: stem})
    _, ldr = probes._decode(variant)
    g, _ = parse_model(ldr)
    if g is None:
        return None
    checks = probes.measured_overlaps(g, cfg)
    if checks["static_collision"]["missing_meshes"]:
        return None
    hits = checks["static_collision"]["collisions"]
    pairs = {tuple(sorted(h["parts"])) for h in hits
             if h["depth_ldu"] > overlap_limit(cfg, h["category"]) + DEPTH_EPS_LDU}
    pairs.update(tuple(sorted(p)) for p in checks["duplicates"]["pairs"])
    prefix_pairs = [list(p) for p in sorted(pairs) if p[1] <= k]
    depth = max((h["depth_ldu"] for h in hits if max(h["parts"]) == k), default=0.)
    geom = features._geometry(g, k)
    return dict(stem=stem, clear=not prefix_pairs, depth_ldu=depth,
                radius_ldu=geom["radius_ldu"] if geom else None,
                conflicts=prefix_pairs, remaining=[list(p) for p in sorted(pairs) if p[1] > k])


def _consistent(report, original, plan):
    checks = report["checks"]
    if {k: v["status"] for k, v in checks.items()} != original["checks"]:
        raise ValueError("报告的检查状态与当前装配复验不一致")
    hits = {tuple(sorted(h["parts"])): h["depth_ldu"]
            for h in checks["static_collision"]["collisions"]}
    expected = {tuple(z["parts"]): z["depth_ldu"] for z in original["faults"]}
    if (set(plan.pairs) != set(expected)
            or set(hits) != {p for p, depth in expected.items() if depth is not None}
            or any(not isclose(d, expected[p], abs_tol=DEPTH_EPS_LDU) for p, d in hits.items())):
        raise ValueError("冲突证据不一致，请重新验证当前版本")


def plan_tyre(text, ldr, report, *, budget=5000):
    """在尽量多保留原动作的前提下，尝试原轮毂、原接口、最多两处换胎。

    调用方负责核实请求与版本，且任务允许换胎。LDraw 按生成顺序排列。
    prefix_only 只提供可试的首件，不保证生成结果。local_repair 仅通过阶段性初筛。
    """
    plan = static_plan(text, ldr, report)
    d = dict(status="unknown", keep=plan.max_keep if plan else None, first_action=None,
             selected=None, options=[], guided_prefix=None, repaired_text=None, edits=[],
             mechanism=None, search=None)
    if not plan:
        states = [report["checks"][s]["status"] for s in ("static_collision", "duplicates")]
        return dict(d, status="no_conflict") if states == ["PASS", "PASS"] else d

    k = plan.max_keep
    d["first_conflicts"] = [list(pair) for pair in plan.pairs if pair[1] == k]
    checks = report["checks"]
    wheels = checks.get("wheel_count", {})
    if (checks["static_collision"]["status"] != "FAIL"
            or checks["static_collision"].get("missing_meshes") != []
            or wheels.get("expected") != 4 or wheels.get("status") != "PASS"):
        return d

    study = RepairStudy(text)
    cfg = report.get("config", {})
    tau = cfg.get("static_tolerance_ldu")
    if (type(tau) not in (int, float) or not isfinite(tau) or tau < 0
            or cfg != dict(study._defaults, static_tolerance_ldu=tau)):
        raise ValueError("只支持项目默认配置及静态容差覆盖")
    d["tolerance_ldu"] = tau
    tree = study.tree
    try:
        choices = probes.tyre_options(tree, k)
    except ValueError:
        return dict(d, status="not_applicable")
    catalog = bn.load_catalog()
    names = [catalog.id_to_name[p.part_id] for p in tree.parts]
    sets, unresolved = features.wheel_sets(names, report.get("connections", []))
    parent = tree.edges[k-1].parent
    if (unresolved or len(sets) != 4 or not any(r == parent and t == k for r, t, _ in sets)):
        return d
    d.update(rim=parent, original=report["parts"][k])
    try:
        src = study.original(tau)
        if src["missing_meshes"] or src["unresolved"] or len(src["wheels"]) != 4:
            return d
        _consistent(report, src, plan)
        if set(sets) != {(w["rim"], w["tyre"], w["support"]) for w in src["wheels"]}:
            raise ValueError("报告轮组与当前装配复验不一致")
        for stem in choices:
            trial = _trial(tree, k, stem, cfg)
            if trial is None:
                return d
            d["options"].append(trial)
    except FileNotFoundError:
        return d
    clear = [o["stem"] for o in d["options"] if o["clear"]]
    if not clear:
        return dict(d, status="no_fit")
    # 最早的碰撞一端已在保护区。限定只换末端胎时，任何完整解都必须改变 k。
    result = study.solve(k, moves=False, max_edits=2, tolerance=tau, budget=budget)
    d["search"] = result.summary()
    if result.witness:
        w = result.witness
        edits = [(op.step, op.new) for op in w.actions]
        if not edits or edits[0][0] != k or edits[0][1] not in clear:
            raise ValueError("整车修法与首件复验不一致")
        chosen = edits[0][1]
        d.update(status="local_repair", edits=edits, repaired_text=w.text, mechanism=w.mechanism)
    elif len(clear) == 1:
        chosen = clear[0]
        d.update(status="prefix_only")
    else:
        return dict(d, status="multiple_options")

    variant = probes.retyre(tree, {k: chosen})
    replacement = bn.serialize_tree(variant)
    action = "".join(replacement.splitlines(keepends=True)[2*k-1:2*k+1])
    prefix = plan.prefix(k)+action
    parsed = bn.parse_sample(prefix)
    if (parsed.error or len(parsed.tree.parts) != k+1
            or bn.graph_to_ldr(bn.tree_to_graph(parsed.tree)).splitlines() !=
            bn.graph_to_ldr(bn.tree_to_graph(variant)).splitlines()[:k+1]):
        raise ValueError("首件动作不能独立拼接到原前缀")
    return dict(d, selected=chosen, first_action=action, guided_prefix=prefix)


def _verify(ldr, tolerance):
    if tolerance is None:
        return verify(ldr, required_wheels=4)
    with TemporaryDirectory() as tmp:
        config = Path(tmp)/"config.yaml"
        config.write_text(f"static_tolerance_ldu: {tolerance}\n", encoding="utf-8")
        return verify(ldr, required_wheels=4, config=config)


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)+"\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--budget", type=int, default=5000, help="整车换胎组合的搜索上限")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--report", type=Path, help="来自同一装配、按生成顺序编号的验证报告")
    source.add_argument("--tolerance", type=float, help="复验时使用的静态容差，单位 LDU")
    parser.add_argument("--output", type=Path, help="将装配、报告和判断证据保存到空目录")
    args = parser.parse_args(argv)
    if args.budget < 0 or (args.tolerance is not None and
                           (not isfinite(args.tolerance) or args.tolerance < 0)):
        parser.error("预算与静态容差须为非负有限数")
    if args.output and args.output.exists() and any(args.output.iterdir()):
        raise FileExistsError(f"请为新结果指定空目录 {args.output}")
    text = args.sequence.read_text(encoding="utf-8-sig")
    if not text.endswith("\n"):
        text += "\n"
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError(f"原装配解析失败 {parsed.error}")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))
    report = (json.loads(args.report.read_text(encoding="utf-8-sig")) if args.report
              else _verify(ldr, args.tolerance))
    decision = plan_tyre(text, ldr, report, budget=args.budget)
    print(_json(decision), end="")
    if args.output:
        files = {"before.json": _json(report), "decision.json": _json(decision),
                 "original.path": text, "original.ldr": ldr}
        if decision["guided_prefix"]:
            files["guided.path"] = decision["guided_prefix"]
        if decision["repaired_text"]:
            updated = decision["repaired_text"]
            model = bn.graph_to_ldr(bn.tree_to_graph(bn.parse_sample(updated).tree))
            after = _verify(model, decision["tolerance_ldu"])
            files.update({"repaired.path": updated, "repaired.ldr": model, "after.json": _json(after)})
        args.output.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            with (args.output/name).open("x", encoding="utf-8") as dest:
                dest.write(data)


if __name__ == "__main__":
    main()
