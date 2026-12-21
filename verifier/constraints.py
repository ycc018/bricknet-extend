"""从完整连接图找刚体和独立转轴。编号始终指向当前 LDraw 中的零件实例。"""

from collections import Counter, defaultdict
from itertools import combinations

import networkx as nx
import numpy as np
from bricknet import load_connector_list, load_connectors

from .topology import DEPTH_EPS_LDU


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


def constraints(g, cfg, wheels):
    fixed = nx.Graph()
    fixed.add_nodes_from(range(len(g.part_ids)))
    connections = []
    invalid = []
    shallow = []
    shaft_wheels = defaultdict(set)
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
        if pair == {"cross", "axle"}:
            # parse_ldr 规范化为 a=十字孔、b=轴；rot[0] 为绕轴角（弧度）。
            hole, shaft = axis(g, e, "a"), axis(g, e, "b")
            angle, offset = axis_errors([hole, shaft])
            # 在孔轴上求两条有限线段的交集，不能把轴伸出孔外的部分计入。
            p, d, half = hole
            q, f, length = shaft
            center = float((q - p) @ d)
            span = length * abs(float(f @ d))
            overlap = max(0.0, min(half, center + span) - max(-half, center - span))
            required = max(cfg["min_cross_engagement_ldu"], 2 * half * cfg["min_cross_engagement_ratio"])
            twist = abs((float(np.degrees(e["rot"][0])) + 45) % 90 - 45)
            edge.update(angle_error_deg=angle, offset_ldu=offset, twist_error_deg=twist,
                        engagement_ldu=overlap, engagement_ratio=overlap / (2 * half),
                        hole_length_ldu=2 * half, required_engagement_ldu=required)
            if a in wheels:
                shaft_wheels[b].add(a)
            if max(angle, twist) > cfg["axis_angle_tolerance_deg"] or offset > cfg["axis_offset_tolerance_ldu"]:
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
        elif family == "hinge" or pair in ({"socket", "axle"}, {"socket", "pin"}):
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
        elif angle > cfg["axis_angle_tolerance_deg"] or offset > cfg["axis_offset_tolerance_ldu"]:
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
