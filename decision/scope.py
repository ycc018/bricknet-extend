"""从阶段一失败证据中提取可能的修改对象，编号使用当前 LDraw 实例。"""

from itertools import combinations
from math import cos, radians

import bricknet as bn
import numpy as np


def _edge(report, index):
    edges = report["connections"]
    if type(index) is not int or not 0 <= index < len(edges):
        raise ValueError("连接索引无效")
    return edges[index]


def _pair(parts, count):
    if (not isinstance(parts, (tuple, list)) or len(parts) != 2 or parts[0] == parts[1]
            or any(type(i) is not int or not 0 <= i < count for i in parts)):
        raise ValueError("机械证据中的零件对无效")
    return parts


def _locking_mounts(report, joint):
    # 只看圆孔转轴旁、确实出现在锁死路径上的十字孔。不把同轴轮毂当作支座。
    shafts = set()
    for i in joint["edges"]:
        edge = _edge(report, i)
        if edge["subtypes"] == ["socket", "axle"]:
            shafts.add(edge["parts"][1])
    path = joint["fixed_path"]
    links = {frozenset(pair) for pair in zip(path, path[1:])}
    for edge in report["connections"]:
        if edge["kind"] == "fixed" and edge["subtypes"] == ["cross", "axle"]:
            hole, shaft = edge["parts"]
            if shaft in shafts and frozenset((hole, shaft)) in links and hole not in joint["wheels"]:
                yield hole


def _axles(report):
    """独立的双轮直轴。随动刚体加上直接支座，不沿凸点扩张至整车。"""
    for joint in report["joints"]:
        if not joint["target"] or joint["constraint_status"] != "PASS" or len(joint["wheels"]) != 2:
            continue
        edges = [_edge(report, i) for i in joint["edges"]]
        if not edges or any(e["subtypes"] != ["socket", "axle"] for e in edges):
            continue
        moving = set(joint["moving"])
        wheels = set(joint["wheels"])
        shafts = {e["parts"][1] for e in edges}
        supports = {e["parts"][0] for e in edges}
        if len(shafts) == 1 and (shafts | wheels) <= moving and supports.isdisjoint(moving):
            direction = np.asarray(joint["direction"], dtype=float)
            if direction.shape != (3,) or not np.isclose(np.linalg.norm(direction), 1):
                raise ValueError("轴方向必须是单位向量")
            yield wheels, moving | supports, direction


def _static_targets(report, steps):
    checks = report["checks"]
    # 相同型号和位姿的副本也可能被报告为穿插。先保留每组最早放入的一件。
    copies = {max(pair, key=steps.__getitem__) for pair in checks["duplicates"].get("pairs", [])}
    if copies:
        yield "PART", "DUPLICATE", copies
    pairs = [set(h["parts"]) for h in checks["static_collision"].get("collisions", [])
             if copies.isdisjoint(h["parts"])]
    if not pairs:
        return
    wheels = set(checks.get("wheel_count", {}).get("detected", []))
    involved = set.union(*pairs)
    shared = set.intersection(*pairs)
    for part in sorted(shared):
        yield "PART", "STATIC_COLLISION", {part}

    # 独立轮胎可以分处多个轮位。所有冲突都能通过换胎触及才列为一组。
    catalog = bn.load_catalog()
    tyres = set()
    rims = set()
    for edge in report["connections"]:
        if edge["kind"] != "fixed" or edge["family"] != "fixed":
            continue
        ends = set(edge["parts"])
        if ends & wheels:
            for i in (ends - wheels) & involved:
                pid = catalog.stem_to_id.get(report["parts"][i])
                if pid is not None and catalog.id_to_name[pid].startswith("tyre "):
                    tyres.add(i)
                    rims.update(ends & wheels)
    if all(pair & tyres for pair in pairs):
        if not shared & tyres:
            yield "PART", "TYRE_CONTACT", tyres
        yield "MOUNT", "RIM_TYRE_FIT", tyres | rims
        return

    # 两根独立轴左右各有一对轮毂相撞，两组都可以作为整体移位的候选。
    if len(pairs) == 2 and len(involved) == 4:
        threshold = cos(radians(report["config"]["axis_angle_tolerance_deg"]))
        for (wa, a, da), (wb, b, db) in combinations(_axles(report), 2):
            if abs(da @ db) < threshold or not a.isdisjoint(b):
                continue
            if all(pair & wa and pair & wb for pair in pairs):
                yield "MODULE", "AXLE_SPACING", a
                yield "MODULE", "AXLE_SPACING", b


def _mount_group(report, edge, reason):
    """仅在轮毂侧和安装基准属于不同刚体时，提出整体重新就位的试验。"""
    rim, reference = edge["parts"]
    if rim not in report["checks"].get("wheel_count", {}).get("detected", []):
        return
    for body in report["bodies"]:
        if rim in body and reference not in body:
            yield "MOUNT", reason, set(body)


def targets(report, steps=None):
    """上层已检查序列对齐及全部静态冲突对。"""
    if steps is None:
        steps = range(len(report["parts"]))
    for edge in report["connections"]:
        _pair(edge["parts"], len(steps))
    yield from _static_targets(report, steps)
    fixed = report["checks"]["fixed_fit"]
    if fixed["status"] == "FAIL":
        for index in fixed["invalid_edges"]:
            edge = _edge(report, index)
            if edge["subtypes"] == ["cross", "axle"] and edge.get("reason") == "CROSS_MISALIGNED":
                yield from _mount_group(report, edge, "CROSS_MISALIGNED")
    clip = report["checks"].get("clip_fit", {})
    if clip.get("status") == "FAIL":
        for index in clip["invalid_edges"]:
            edge = _edge(report, index)
            if edge["subtypes"] == ["clip", "bar"] and edge["clip_fit"]["status"] == "FAIL":
                yield from _mount_group(report, edge, "CLIP_NOT_SEATED")

    for joint in report["joints"]:
        if not joint["target"]:
            continue
        if joint["constraint_status"] == "FAIL" and joint.get("reason") == "AXIS_LOCKED":
            for mount in _locking_mounts(report, joint):
                yield "MOUNT", "AXIS_LOCKED", {mount}
        rotation = joint["rotation"]
        if rotation["status"] == "FAIL" and rotation.get("reason") == "ROTATION_BLOCKED":
            ends = {p for i in joint["edges"] for p in _edge(report, i)["parts"]}
            supports = ends - set(joint["moving"])
            for part in _pair(rotation["parts"], len(steps)):
                yield "MOUNT" if part in supports else "PART", "ROTATION_BLOCKED", {part}
