"""从 BrickNet 原始装配序列提取独立轮胎、轮毂及回退切点的机械证据。"""
import argparse
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
import json
from pathlib import Path

import bricknet as bn
from bricknet.collision import data_dir, penetration
from verifier.mesh_paths import mesh_paths
import numpy as np

from verifier import verify
from verifier.topology import parse_model


def wheel_sets(names, connections):
    """沿双向连接取一对一的轮毂与胎。返回 (轮毂、胎、直接支承件) 与未配对零件。"""
    rims = {i for i, s in enumerate(names) if s.startswith("wheel rim ") and "tyre" not in s}
    tyres = {i for i, s in enumerate(names) if s.startswith("tyre ")}
    matches, supports = defaultdict(set), defaultdict(set)
    for edge in connections:
        a, b = edge["parts"]
        if b in rims:
            a, b = b, a
        if a not in rims:
            continue
        if b in tyres and edge["family"] == edge["kind"] == "fixed":
            matches[a].add(b)
            matches[b].add(a)
        elif (b not in rims | tyres and edge["family"] in ("axle", "hinge")
              and edge["kind"] in ("fixed", "pivot", "wheel_clip")):
            supports[a].add(b)
    wheels = []
    pending = rims | tyres
    for rim in sorted(rims):
        if len(matches[rim]) != 1:
            continue
        tyre, = matches[rim]
        if len(matches[tyre]) != 1:
            continue
        support = next(iter(supports[rim])) if len(supports[rim]) == 1 else None
        wheels.append((rim, tyre, support))
        pending.difference_update((rim, tyre))
    return wheels, sorted(pending)


@lru_cache(maxsize=128)
def _envelope(pid, directory):
    """固定接口的局部 Y 轴给出胎轴。由碰撞网格顶点求同轴最小外包圆柱。"""
    stem = bn.load_catalog().id_to_stem[pid]
    mesh = directory / "cvx" / f"{stem}.cvx.obj"
    if not mesh.is_file():
        return None
    frames = [bn.load_connectors()[pid][(sub, pol)][i]
              for kind, sub, pol, i, _ in bn.load_connector_list()[pid] if kind == "fixed"]
    if not frames:
        return None
    axis = frames[0][:3, 1]
    origin = frames[0][:3, 3]
    for other in frames[1:]:
        if (abs(axis @ other[:3, 1]) < 1 - 1e-7
                or np.linalg.norm(np.cross(other[:3, 3] - origin, axis)) > 1e-4):
            return None
    with mesh.open(encoding="utf-8") as f:
        vertices = np.array([line.split()[1:4] for line in f if line.startswith("v ")], dtype=float)
    if vertices.size == 0 or not np.isfinite(vertices).all():
        return None
    delta = vertices - origin
    z = delta @ axis
    radius = np.linalg.norm(delta - z[:, None] * axis, axis=1).max()
    center = origin + axis * (z.min() + z.max()) / 2
    return center, axis, float(radius), float((z.max() - z.min()) / 2)


def _geometry(g, tyre):
    local = _envelope(g.part_ids[tyre], data_dir().resolve())
    if local is None:
        return None
    center, axis, radius, half = local
    t = g.transforms[tyre]
    return dict(center_ldu=(t[:3, :3] @ center + t[:3, 3]).tolist(),
                axis=(t[:3, :3] @ axis).tolist(), radius_ldu=radius, half_width_ldu=half)


def spacing(a, b):
    """只比较轴线近乎平行且胎宽区间重叠的轮胎。负值是风险提示，不能替代网格复验。"""
    axis = np.array(a["axis"])
    if abs(axis @ b["axis"]) < 1 - 1e-7:
        return None
    delta = np.array(b["center_ldu"]) - a["center_ldu"]
    offset = float(delta @ axis)
    overlap = a["half_width_ldu"] + b["half_width_ldu"] - abs(offset)
    if overlap <= 1e-5:
        return None
    distance = float(np.linalg.norm(delta - offset * axis))
    return dict(distance_ldu=distance, gap_ldu=distance - a["radius_ldu"] - b["radius_ldu"],
                axial_offset_ldu=abs(offset))


def rigid_domains(parents, pairs):
    """改变一条父子安装关系、保持所有后代的相对位姿。仅跨界碰撞可能消失。

    适用于原装配树上的刚体变换，不能用来排除换件、分拆子树或随机重写。
    此处为必要条件，尚未检查新位置是否存在、额外连接能否保持和是否引入新碰撞。
    """
    if (not parents or parents[0] is not None
            or any(type(p) is not int or not 0 <= p < j for j, p in enumerate(parents[1:], 1))):
        raise ValueError("装配树需要一个根，每件的父节点必须先装")
    if not pairs:
        return []
    children = [{i} for i in range(len(parents))]
    for i in range(len(parents)-1, 0, -1):
        children[parents[i]].update(children[i])
    rows = []
    for i in range(1, len(parents)):
        moved = children[i]
        crossing, unchanged = [], []
        for a, b in pairs:
            if (a in moved) != (b in moved):
                crossing.append([a, b])
            else:
                unchanged.append([a, b])
        if crossing:
            rows.append(dict(root=i, parts=sorted(moved), crossing=crossing,
                             unchanged=unchanged, covers_all=not unchanged))
    return rows


def _cut(k, sets, pairs, unresolved, domains):
    complete = [(r, t) for r, t, _ in sets if max(r, t) < k]
    split = [(r, t) for r, t, _ in sets if min(r, t) < k <= max(r, t)]
    roots = {i: r for r, t, _ in sets for i in (r, t)}
    support = {r: s for r, _, s in sets}
    related = [(roots[i], roots[j]) for i, j in pairs
               if i in roots and j in roots and roots[i] != roots[j]]
    frozen = None
    if not unresolved and all(support[r] is not None for pair in related for r in pair):
        frozen = sum(max(support[r], support[t]) < k for r, t in related)
    roles = {r: "rim" for r, _, _ in sets}
    roles.update({t: "tyre" for _, t, _ in sets})
    roles.update({s: "support" for _, _, s in sets if s is not None})
    eligible = [z for z in domains if z["root"] >= k]
    return dict(keep=k, complete=len(complete), split=len(split),
                next_role=roles.get(k, "unknown" if k in unresolved else "other"),
                max_crossing=max((len(z["crossing"]) for z in eligible), default=0),
                single_move_roots=[z["root"] for z in eligible if z["covers_all"]],
                split_pairs=[list(p) for p in split],
                editable_tyres=sorted(t for _, t, _ in sets if t >= k),
                locked_pairs=[[i, j] for i, j in pairs if max(i, j) < k],
                cross_hits=sum(min(i, j) < k <= max(i, j) for i, j in pairs),
                both_supports_kept=frozen)


def _support_info(sets, edges):
    """区分支座扇出的轮数和它连接到周围结构的独立凸点接触数。"""
    result = []
    for s in sorted({x for _, _, x in sets if x is not None}):
        rims = [r for r, _, j in sets if j == s]
        links = set()
        for e in edges:
            if s not in e["parts"] or e["family"] != "stud" or e["kind"] != "fixed":
                continue
            a, b = sorted(zip(e["parts"], e["connectors"]))
            links.add((a, b))
        result.append(dict(part=s, rims=rims, wheel_count=len(rims), stud_links=len(links)))
    return result


@mesh_paths()
def analyze(text, keeps, *, config=None):
    """重建原车，所有索引与装配步骤一致。报告、位姿和切点来自同一个输入版本。"""
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError(f"装配序列不完整或解析失败 {parsed.error}")
    tree = parsed.tree
    ks = list(keeps)
    if any(type(k) is not int or not 0 < k < len(tree.parts) for k in ks):
        raise ValueError("保留件数必须是小于原车件数的正整数")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(tree))
    g, status = parse_model(ldr)
    if g is None or list(g.part_ids) != [p.part_id for p in tree.parts]:
        raise ValueError(f"无法保持装配步骤与零件编号一致 {status}")
    report = verify(ldr, required_wheels=4, **({} if config is None else {"config": config}))
    checks = report["checks"]
    names = [bn.load_catalog().id_to_name[pid] for pid in g.part_ids]
    sets, unresolved = wheel_sets(names, report["connections"])
    rotation = defaultdict(list)
    for joint in report["joints"]:
        for rim in joint["wheels"]:
            rotation[rim].append(joint["rotation"]["status"])
    wheels, geo = [], {}
    for r, t, s in sets:
        shape = _geometry(g, t)
        if shape is not None:
            geo[t] = shape
        wheels.append(dict(rim=r, tyre=t, support=s, tyre_model=report["parts"][t],
                           rotation=rotation[r][0] if len(rotation[r]) == 1 else "UNKNOWN",
                           geometry=shape))
    unknown = sorted(t for _, t, _ in sets if t not in geo)
    lanes = []
    for i, j in combinations(sorted(geo), 2):
        pair = spacing(geo[i], geo[j])
        if pair is not None:
            depth = penetration(g.part_ids[i], g.transforms[i], g.part_ids[j], g.transforms[j])
            lanes.append(dict(tyres=[i, j], **pair, depth_ldu=float(depth)))
    collision = checks["static_collision"]
    hits = {tuple(sorted(h["parts"])): h["depth_ldu"] for h in collision["collisions"]}
    duplicates = {tuple(sorted(p)) for p in checks["duplicates"]["pairs"]}
    pairs = sorted(hits.keys() | duplicates)
    parents = [None] * len(tree.parts)
    for edge in tree.edges:
        parents[edge.child] = edge.parent
    domains = rigid_domains(parents, pairs)
    direct = {i for r, t, _ in sets for i in (r, t)} | set(unresolved)
    supports = {s for _, _, s in sets}
    known = not unresolved and None not in supports and not checks["wheel_count"]["unresolved"]
    return dict(parts=report["parts"], wheels=wheels, unresolved=unresolved, lanes=lanes,
                supports=_support_info(sets, report["connections"]),
                unknown_geometry=unknown, missing_meshes=collision["missing_meshes"],
                min_gap_ldu=(min((p["gap_ldu"] for p in lanes), default=None)
                             if not unknown and not unresolved else None),
                static_tolerance_ldu=report["config"]["static_tolerance_ldu"],
                checks={name: check["status"] for name, check in checks.items()},
                faults=[dict(parts=list(pair), depth_ldu=hits.get(pair), duplicate=pair in duplicates)
                        for pair in pairs],
                direct_hits=sum(bool(direct.intersection(p)) for p in pairs),
                support_hits=sum(bool(supports.intersection(p)) for p in pairs) if known else None,
                rotation_pass=sum(w["rotation"] == "PASS" for w in wheels),
                rotation_fail=sum(w["rotation"] == "FAIL" for w in wheels),
                mechanism=checks["mechanism"]["status"],
                rigid_moves=domains,
                cuts=[_cut(k, sets, pairs, unresolved, domains) for k in ks])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", type=Path, help="完整的 BrickNet .path 序列")
    ap.add_argument("--keep", nargs="+", type=int, required=True)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args(argv)
    data = analyze(args.path.read_text(encoding="utf-8-sig"), args.keep)
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
