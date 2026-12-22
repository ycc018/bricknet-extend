"""两辆已知车的受控实验。每个版本重新装配，限定可改的动作与零件。"""
import argparse
import csv
from dataclasses import replace
from functools import lru_cache
from itertools import product
import json
from pathlib import Path

import bricknet as bn
from verifier import inspect_assembly, load_config
from verifier.topology import DEPTH_EPS_LDU, parse_model

from .gain import screen_passed
from .first_action import check_action
from .mechanical_features import analyze


def examples():
    root = Path(__file__).resolve().parent.parent / "tests" / "models"
    return tuple(bn.parse_sample((root / f"{name}.path").read_text(encoding="utf-8")).tree
                 for name in ("n09-12203-0", "n10-12101-0"))


def _decode(tree):
    text = bn.serialize_tree(tree)
    parsed = bn.parse_sample(text)
    if parsed.error or parsed.tree != tree:
        raise ValueError("无法按原顺序重新装配")
    return text, bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))


def common_prefix(before, after):
    """同时比对动作和世界位姿，返回未动的最长前缀件数。"""
    a, x = _decode(before)
    b, y = _decode(after)
    lines1, lines2 = a.splitlines(), b.splitlines()
    for i, (u, v) in enumerate(zip(x.splitlines(), y.splitlines())):
        if u != v or lines1[:2*i+1] != lines2[:2*i+1]:
            return i
    return min(len(before.parts), len(after.parts))


def changed_poses(before, after):
    if before.parts != after.parts:
        raise ValueError("需要一一对应的零件")
    old = _decode(before)[1].splitlines()
    new = _decode(after)[1].splitlines()
    return [i for i, (u, v) in enumerate(zip(old, new, strict=True))
            if list(map(float, u.split()[2:14])) != list(map(float, v.split()[2:14]))]


def remove_leaves(tree, ids):
    removed = set(ids)
    if (0 in removed or not removed.issubset(range(len(tree.parts)))
            or any(e.parent in removed for e in tree.edges)):
        raise ValueError("删减实验只允许删除叶节点")
    keep = [i for i in range(len(tree.parts)) if i not in removed]
    index = {i: j for j, i in enumerate(keep)}
    edges = tuple(replace(e, parent=index[e.parent], child=index[e.child])
                  for e in tree.edges if e.child not in removed)
    return replace(tree, parts=tuple(tree.parts[i] for i in keep), edges=edges)


@lru_cache(maxsize=64)
def _tyres(subtype, conn):
    catalog = bn.load_catalog()
    return tuple(sorted(catalog.id_to_stem[i] for i, name in enumerate(catalog.id_to_name)
                        if name.startswith("tyre ") and catalog.conn_counts[i].get(subtype, 0) > conn))


def tyre_options(tree, i):
    """只对独立末端轮胎，按原固定接口类型、极性与编号找候选。兼容需另行复验。"""
    cat = bn.load_catalog()
    edge = next((e for e in tree.edges if e.child == i), None)
    if (not isinstance(edge, bn.FixedEdge) or any(e.parent == i for e in tree.edges)
            or not cat.id_to_name[tree.parts[i].part_id].startswith("tyre ")
            or not cat.id_to_name[tree.parts[edge.parent].part_id].startswith("wheel rim ")):
        raise ValueError("需为轮毂上的末端轮胎")
    subtype = (str(edge.child_sub // 2), "on" if edge.child_sub % 2 else "in")
    return list(_tyres(subtype, edge.child_conn))


def retyre(tree, changes):
    parts = list(tree.parts)
    for i, stem in changes.items():
        if stem not in tyre_options(tree, i):
            raise ValueError("找不到指定轮胎或接口不同")
        parts[i] = replace(parts[i], part_id=bn.load_catalog().stem_to_id[stem])
    return replace(tree, parts=tuple(parts))


def next_tyre(tree, keep):
    """限定下一步复用原轮毂与连接行。可行种类数不代表随机模型概率。"""
    if type(keep) is not int or not 0 < keep < len(tree.parts):
        raise ValueError("需要非空、可续写的装配前缀")
    try:
        stems = tyre_options(tree, keep)
    except ValueError:
        return []
    text = bn.serialize_tree(tree)
    results = []
    for stem in stems:
        variant = retyre(tree, {keep: stem})
        part = "".join(bn.serialize_tree(variant).splitlines(keepends=True)[2*keep-1:2*keep+1])
        raw = check_action(text, keep, part)
        results.append(dict(stem=stem, state=raw.state, pairs=[list(p) for p in raw.pairs]))
    return results


def stud_move(tree, i, choice):
    """仅切换原父子件间同类接口编号与相对朝向。"""
    a, b, yaw = choice
    if not any(e.child == i and isinstance(e, bn.StudEdge) for e in tree.edges):
        raise ValueError("要求原动作是凸点安装")
    return replace(tree, edges=tuple(replace(e, parent_conn=a, child_conn=b, yaw=yaw)
                                     if e.child == i else e for e in tree.edges))


def stud_options(tree, i):
    edge = next(e for e in tree.edges if e.child == i)
    counts = bn.load_catalog().conn_counts
    n = counts[tree.parts[edge.parent].part_id][(edge.parent_sub.name, None)]
    m = counts[tree.parts[i].part_id][(edge.child_sub.name, None)]
    unique = {}
    # Preserve the original orientation modulo a quarter turn, including diagonal studs.
    for choice in product(range(n), range(m), range(edge.yaw % 90, 360, 90)):
        variant = stud_move(tree, i, choice)
        _, ldr = _decode(variant)
        # 用位置和旋转矩阵去重，不让 0 与 -0 或等价接口重复计数。
        key = tuple(map(float, ldr.splitlines()[i].split()[2:14]))
        unique.setdefault(key, choice)
    return list(unique.values())


def measured_overlaps(g, cfg):
    """读取包括容差内配合在内的实际深度，保留每对零件的连接类别。"""
    raw = dict(cfg, static_tolerance_ldu=0., fit_tolerance_ldu=0.)
    return inspect_assembly(g, raw, 4).checks


def static(tree):
    """筛选端点，先保留 >1e-4 LDU 的深度，再分别按 1 与 0.5 比较。"""
    _, ldr = _decode(tree)
    g, _ = parse_model(ldr)
    if g is None:
        raise ValueError("实验版本不能重建")
    checks = measured_overlaps(g, load_config())
    if checks["static_collision"]["missing_meshes"]:
        raise ValueError("缺少碰撞网格")
    hits = checks["static_collision"]["collisions"]
    ok = all(checks[k]["status"] == "PASS" for k in ("connectivity", "duplicates", "wheel_count"))
    return dict(other_static_ok=ok,
                pairs=[h["parts"] for h in hits if h["depth_ldu"] > 1 + DEPTH_EPS_LDU],
                tight_pairs=[h["parts"] for h in hits if h["depth_ldu"] > .5 + DEPTH_EPS_LDU],
                max_depth_ldu=max((h["depth_ldu"] for h in hits), default=0.0))


def screen(before, d):
    return (len(d["wheels"]) == 4 and not d["unresolved"]
            and all(d["checks"].get(k) == "PASS" for k in
                    ("parse", "connectivity", "duplicates", "static_collision", "wheel_count"))
            and screen_passed(before, d["checks"], target="static_collision"))


def run(output):
    """导出端点表与典型模型。通过快速静态检查的装配全部重新运行验证器。"""
    output.mkdir(parents=True, exist_ok=True)
    truck, kart = examples()
    rows = []
    examples_data = {}
    before = {}
    for name, original in (("truck", truck), ("kart", kart)):
        before[name] = analyze(bn.serialize_tree(original), [])["checks"]

    def test(family, tree, choices, label="", quick=None):
        name = family.split("_")[0]
        original = truck if name == "truck" else kart
        prefix = common_prefix(original, tree)
        s = static(tree) if quick is None else quick
        text, ldr = _decode(tree)
        clean = not s["pairs"] and s["other_static_ok"]
        d = analyze(text, []) if label or clean else None
        passed = bool(clean and screen(before[name], d))
        if label:
            (output / (label+".path")).write_text(text, encoding="utf-8")
            (output / (label+".ldr")).write_text(ldr, encoding="utf-8")
            moved_ids = changed_poses(original, tree) if original.parts == tree.parts else None
            examples_data[label] = dict(prefix=prefix, moved=moved_ids, screen=passed, **s, **d)
        rows.append(dict(family=family, choices=choices, label=label, prefix=prefix,
                         pairs=json.dumps(s["pairs"]), tight_pairs=json.dumps(s["tight_pairs"]),
                         max_depth_ldu=round(s["max_depth_ldu"], 6),
                         other_static_ok=int(s["other_static_ok"]), screen=int(passed),
                         static_half=int(not s["tight_pairs"] and s["other_static_ok"]),
                         rotation_pass=d["rotation_pass"] if d else "", mechanism=d["mechanism"] if d else ""))
        return passed

    for ids, label in (([], "01-truck"), ([6], "02-truck-no-6"), ([9], "03-truck-no-9"),
                       ([6, 9], "04-truck-no-guards")):
        test("truck_remove", remove_leaves(truck, ids), str(ids), label)

    # 保留两块挡泥板，同时遍历原父件上的同类安装点。
    moved = False
    for first, second in product(stud_options(truck, 6), stud_options(truck, 9)):
        modified = stud_move(stud_move(truck, 6, first), 9, second)
        s = static(modified)
        label = "05-truck-relocated" if not moved and s["other_static_ok"] and not s["pairs"] else ""
        ok = test("truck_mount", modified, str((first, second)), label, quick=s)
        moved = moved or ok

    ids = (7, 9, 12, 14)
    for stems in product(*(tyre_options(kart, i) for i in ids)):
        label = {("51011",)*4: "06-kart", ("51011",)*2 + ("50951",)*2: "07-kart-two-small",
                 ("50951",)*4: "08-kart-four-small"}.get(stems, "")
        test("kart_tyres", retyre(kart, dict(zip(ids, stems))), "/".join(stems), label)
    for choice in stud_options(kart, 10):
        test("kart_mount", stud_move(kart, 10, choice), str(choice))
    for choice in stud_options(kart, 5):
        test("kart_mount_first", stud_move(kart, 5, choice), str(choice))
    test("kart_control", stud_move(kart, 10, (8, 3, 90)), "10:g->i", "09-kart-spacing-60")
    test("kart_control", stud_move(stud_move(kart, 10, (10, 3, 90)), 1, (0, 4, 0)),
         "10:g->k,1:i->e", "10-kart-spacing-80")
    test("kart_control", stud_move(kart, 5, (0, 3, 90)), "5:b->a,0->3", "11-kart-first-60")

    with (output/"probes.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output/"examples.json").write_text(json.dumps(examples_data, ensure_ascii=False, indent=2,
                                                   allow_nan=False)+"\n", encoding="utf-8")
    for family, cuts in (("truck_remove", [6]), ("truck_mount", [6]), ("kart_tyres", [12, 11, 10, 9, 7]),
                         ("kart_mount", [10]), ("kart_mount_first", [5])):
        for k in cuts:
            subset = [r for r in rows if r["family"] == family and r["prefix"] >= k]
            print(family, "keep", k, "n", len(subset), "screen", sum(r["screen"] for r in subset),
                  "static_0.5", sum(r["static_half"] for r in subset))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
