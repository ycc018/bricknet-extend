"""从完整连接图找刚体和独立转轴。编号始终指向当前 LDraw 中的零件实例。"""

from collections import Counter, defaultdict
from itertools import combinations

import networkx as nx
import numpy as np
from bricknet import load_connector_list, load_connectors


def connector(g, edge, side):
    pid = g.part_ids[edge[side]]
    return load_connector_list()[pid][edge[side + "_conn"]]


def axis(g, edge, side):
    i = edge[side]
    _, sub, polarity, k, half_length = connector(g, edge, side)
    frame = g.transforms[i] @ load_connectors()[g.part_ids[i]][sub, polarity][k]
    direction = -frame[:3, 1]
    return frame[:3, 3], direction / np.linalg.norm(direction), half_length


def constraints(g, cfg, wheels):
    fixed = nx.Graph()
    fixed.add_nodes_from(range(len(g.part_ids)))
    connections = []
    for e in g.edges:
        a, b = int(e["a"]), int(e["b"])
        family = str(e["family"])
        subs = [connector(g, e, s)[1] for s in ("a", "b")]
        pair = set(subs)
        if family in ("stud", "fixed") or pair == {"cross", "axle"}:
            kind = "fixed"
            fixed.add_edge(a, b)
        elif family == "hinge" or pair in ({"socket", "axle"}, {"socket", "pin"}):
            kind = "pivot"
        else:
            kind = "unknown"
        connections.append(dict(parts=[a, b], family=family, subtypes=subs, kind=kind,
                                connectors=[int(e["a_conn"]), int(e["b_conn"])]))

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
            groups[tuple(sorted((body[a], body[b])))].append(idx)

    degree = Counter(k for u, v in groups if u != v for k in (u, v))
    joints = []
    for (u, v), indices in groups.items():
        a, b = connections[indices[0]]["parts"]
        joint = dict(bodies=[u, v], edges=indices)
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
        moving = max(ends, key=lambda k: len(wheels.intersection(bodies[k])))
        joint["moving"] = bodies[moving]
        joint["wheels"] = sorted(wheels.intersection(bodies[moving]))

        # 同一对刚体上的全部支撑及配合端都要共轴，允许方向相反。
        lines = [axis(g, g.edges[idx], s) for idx in indices for s in ("b", "a")]
        center, direction, _ = lines[0]
        angle = offset = 0.0
        for (p, d, _), (q, f, _) in combinations(lines, 2):
            angle = max(angle, np.degrees(np.arctan2(np.linalg.norm(np.cross(d, f)), abs(d @ f))))
            offset = max(offset, np.linalg.norm(np.cross(p - q, d)), np.linalg.norm(np.cross(p - q, f)))
        joint.update(center_ldu=center.tolist(), direction=direction.tolist(),
                     angle_error_deg=float(angle), offset_ldu=float(offset))
        uncertain = [i for i in unknown if any(body[x] == moving for x in connections[i]["parts"])]
        if angle > cfg["axis_angle_tolerance_deg"] or offset > cfg["axis_offset_tolerance_ldu"]:
            joint.update(constraint_status="FAIL", reason="AXIS_MISALIGNED")
        elif uncertain:
            joint.update(constraint_status="UNKNOWN", reason="UNRESOLVED_CONNECTION", unknown_edges=uncertain)
        else:
            joint["constraint_status"] = "PASS"

    return bodies, connections, unknown, joints
