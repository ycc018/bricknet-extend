"""从完整连接图找刚体和独立转轴。编号始终指向当前 LDraw 中的零件实例。"""

from collections import Counter, defaultdict
from itertools import combinations

import networkx as nx
import numpy as np
from bricknet import load_catalog, load_connector_list, load_connectors

from .topology import BELT_TYRE, DEPTH_EPS_LDU


def misaligned(angle, offset, cfg):
    # LDraw 旋转矩阵取六位小数时，临界角会有约万分之一度的舍入误差。
    return (angle > cfg["axis_angle_tolerance_deg"] + 1e-4 or
            offset > cfg["axis_offset_tolerance_ldu"] + DEPTH_EPS_LDU)


def connector(g, edge, side):
    pid = g.part_ids[edge[side]]
    return load_connector_list()[pid][edge[side + "_conn"]]


def axis(g, edge, side):
    i = edge[side]
    _, sub, polarity, k, half_length = connector(g, edge, side)
    frame = g.transforms[i] @ load_connectors()[g.part_ids[i]][sub, polarity][k]
    direction = -frame[:3, 1]
    return frame[:3, 3], direction / np.linalg.norm(direction), half_length


def axis_errors(lines):
    angle = offset = 0.0
    for (p, d, _), (q, f, _) in combinations(lines, 2):
        angle = max(angle, np.degrees(np.arctan2(np.linalg.norm(np.cross(d, f)), abs(d @ f))))
        offset = max(offset, np.linalg.norm(np.cross(p - q, d)), np.linalg.norm(np.cross(p - q, f)))
    return float(angle), float(offset)


def engagement(hole, shaft):
    # 在孔轴上求两条有限线段的交集，不能把轴伸出孔外的部分计入。
    p, d, half = hole
    q, f, length = shaft
    center = float((q - p) @ d)
    span = length * abs(float(f @ d))
    return max(0.0, min(half, center + span) - max(-half, center - span))


def constraints(g, cfg, wheels, integrated):
    fixed = nx.Graph()
    fixed.add_nodes_from(range(len(g.part_ids)))
    connections = []
    invalid = []
    shallow = []
    shaft_wheels = defaultdict(set)
    tyres = defaultdict(set)
    wheel_parts = wheels.union(integrated)
    catalog = load_catalog()
    names = [catalog.id_to_name[i] for i in g.part_ids]
    wheel_hinges = {frozenset((e["a"], e["b"])) for e in g.edges
                    if e["family"] == "hinge" and wheels.intersection((e["a"], e["b"]))}
    clips = defaultdict(list)
    for e in g.edges:
        a, b = int(e["a"]), int(e["b"])
        family = str(e["family"])
        subs = [connector(g, e, s)[1] for s in ("a", "b")]
        pair = set(subs)
        edge = dict(parts=[a, b], family=family, subtypes=subs,
                    connectors=[int(e["a_conn"]), int(e["b_conn"])])
        idx = len(connections)
        connections.append(edge)
        if family == "fixed" and wheel_parts.intersection((a, b)):
            rim, tyre = (a, b) if a in wheel_parts else (b, a)
            if names[tyre].startswith("tyre ") or names[tyre] == BELT_TYRE:
                edge["tyre"] = tyre
                tyres[rim].add(tyre)
        # 轮毂自带圆柱轴，轴套在支座上。普通把手上的 clip/bar 不据此认定为轮轴。
        journal = (subs == ["clip", "bar"] and b in wheels and
                   "cylindrical axle" in names[b] and "axle bushes" in names[a])
        socket = pair in ({"socket", "axle"}, {"socket", "pin"})
        if journal or (socket and a in wheels):
            hole, shaft = axis(g, e, "a"), axis(g, e, "b")
            angle, offset = axis_errors([hole, shaft])
            overlap = engagement(hole, shaft)
            shorter = 2 * min(hole[2], shaft[2])
            # 有效段完整重叠只证明几何就位，不代表有防脱力。
            fit = dict(insertion_ldu=overlap, shorter_length_ldu=shorter, angle_error_deg=angle,
                       offset_ldu=offset, insertion_ratio=overlap / shorter)
            if misaligned(angle, offset, cfg):
                fit.update(status="FAIL", code="AXIS_MISALIGNED")
            elif overlap + DEPTH_EPS_LDU < shorter:
                fit.update(status="UNKNOWN", code="PARTIAL_BEARING_FIT")
            else:
                fit.update(status="PASS", code="OK")
            edge["bearing_fit"] = fit
        if pair == {"cross", "axle"}:
            # parse_ldr 规范化为 a=十字孔、b=轴；rot[0] 为绕轴角（弧度）。
            hole, shaft = axis(g, e, "a"), axis(g, e, "b")
            angle, offset = axis_errors([hole, shaft])
            half = hole[2]
            overlap = engagement(hole, shaft)
            required = max(cfg["min_cross_engagement_ldu"], 2 * half * cfg["min_cross_engagement_ratio"])
            twist = abs((float(np.degrees(e["rot"][0])) + 45) % 90 - 45)
            edge.update(angle_error_deg=angle, offset_ldu=offset, twist_error_deg=twist,
                        engagement_ldu=overlap, engagement_ratio=overlap / (2 * half),
                        hole_length_ldu=2 * half, required_engagement_ldu=required)
            if a in wheels:
                shaft_wheels[b].add(a)
            if misaligned(max(angle, twist), offset, cfg):
                edge.update(kind="invalid", reason="CROSS_MISALIGNED")
                invalid.append(idx)
                continue
            if overlap + DEPTH_EPS_LDU < required:
                edge.update(kind="unknown", reason="CROSS_SHALLOW")
                shallow.append(idx)
                continue
        if family in ("stud", "fixed") or pair == {"cross", "axle"}:
            kind = "fixed"
            fixed.add_edge(a, b)
        elif family == "hinge" or socket or journal:
            kind = "pivot"
        elif pair == {"clip", "bar"} and frozenset((a, b)) in wheel_hinges:
            # 同一轮架和轮毂上的第二种接口，归入铰链一起核对轴线。
            kind = "wheel_clip"
            clips[frozenset((a, b))].append(idx)
        else:
            kind = "unknown"
        edge["kind"] = kind

    # 固定边的连通分量等价于并查集合并，保留图以便追溯锁死路径。
    bodies = [sorted(group) for group in nx.connected_components(fixed)]
    body = {i: k for k, group in enumerate(bodies) for i in group}
    groups = defaultdict(list)
    unknown = []
    for idx, edge in enumerate(connections):
        a, b = edge["parts"]
        if edge["kind"] == "unknown":
            unknown.append(idx)
        elif edge["kind"] == "pivot":
            u, v = sorted((body[a], body[b]))
            # 锁在同一机架上的不同轴不能共用一条锁死路径。
            groups[u, v, b if u == v else None].append(idx)

    degree = Counter(k for u, v, _ in groups if u != v for k in (u, v))
    joints = []
    for (u, v, _), indices in groups.items():
        a, b = connections[indices[0]]["parts"]
        endpoints = {x for idx in indices for x in connections[idx]["parts"]}
        mounted = wheels.intersection(endpoints)
        for x in endpoints:
            mounted.update(shaft_wheels[x])
        joint = dict(bodies=[u, v], edges=indices, wheels=sorted(mounted))
        if mounted:
            shafts = sorted({connections[i]["parts"][1] for i in indices
                             if connections[i]["subtypes"][1] in ("axle", "pin")})
            if shafts:
                module = "shared_axle" if len(mounted) > 1 else "single_axle"
            elif any(connections[i]["subtypes"] == ["clip", "bar"] for i in indices):
                module = "wheel_journal"
            elif any(catalog.id_to_stem[g.part_ids[i]] == "2496" for i in mounted):
                module = "wheelset"
            elif any(frozenset(connections[i]["parts"]) in clips for i in indices):
                module = "wheel_clip"
            else:
                module = "wheel_hinge"
            joint.update(module=module, shafts=shafts, supports=sorted(endpoints - mounted - set(shafts)),
                         tyres=sorted({t for w in mounted for t in tyres[w]}))
        joints.append(joint)
        if u == v:
            joint.update(constraint_status="FAIL", reason="AXIS_LOCKED",
                         fixed_path=nx.shortest_path(fixed, a, b))
            continue

        # 仅移动独立的末端刚体，另一侧保持静止。单轴支座优先选轴侧。
        ends = [k for k in (body[b], body[a]) if degree[k] == 1]
        if not ends:
            joint.update(constraint_status="UNKNOWN", reason="COUPLED_JOINTS")
            continue
        moving = max(ends, key=lambda k: len(mounted.intersection(bodies[k])))
        joint["moving"] = bodies[moving]

        # 同一对刚体上的全部支撑及配合端都要共轴，允许方向相反。
        clip_edges = [i for idx in indices for i in clips[frozenset(connections[idx]["parts"])]]
        if clip_edges:
            joint["clip_edges"] = clip_edges
        lines = [axis(g, g.edges[idx], s) for idx in indices + clip_edges for s in ("b", "a")]
        center, direction, _ = lines[0]
        angle, offset = axis_errors(lines)
        bad = [i for i in invalid if connections[i]["parts"][1] in endpoints]
        loose = [i for i in shallow if connections[i]["parts"][1] in endpoints]
        for i in bad:
            angle = max(angle, connections[i]["angle_error_deg"])
            offset = max(offset, connections[i]["offset_ldu"])
        joint.update(center_ldu=center.tolist(), direction=direction.tolist(),
                     angle_error_deg=float(angle), offset_ldu=float(offset))
        uncertain = [i for i in unknown if any(body[x] == moving for x in connections[i]["parts"])]
        if bad:
            joint.update(constraint_status="FAIL", reason="CROSS_MISALIGNED", invalid_edges=bad)
        elif misaligned(angle, offset, cfg):
            joint.update(constraint_status="FAIL", reason="AXIS_MISALIGNED")
        elif loose:
            joint.update(constraint_status="UNKNOWN", reason="CROSS_SHALLOW", shallow_edges=loose)
        elif uncertain:
            joint.update(constraint_status="UNKNOWN", reason="UNRESOLVED_CONNECTION", unknown_edges=uncertain)
        else:
            joint["constraint_status"] = "PASS"

    fit = dict(status="FAIL" if invalid else "UNKNOWN" if shallow else "PASS",
               invalid_edges=invalid, shallow_edges=shallow)
    return bodies, connections, unknown, fit, joints
