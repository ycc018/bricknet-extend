"""独立关节的刚体运动采样，长度为 LDU。"""

import math

import numpy as np
from bricknet.collision import penetration
from scipy.spatial.transform import Rotation

from .constraints import axis, connector
from .topology import DEPTH_EPS_LDU


def scan(g, joint, cfg, missing):
    moving = sorted(set(joint["moving"]) - set(missing))
    others = sorted(set(range(len(g.part_ids))) - set(moving) - set(missing))
    center = np.array(joint["center_ldu"])
    direction = np.array(joint["direction"])
    tol = cfg["motion_tolerance_ldu"] + DEPTH_EPS_LDU

    def peak(transform):
        depth, pair = 0.0, None
        for i in moving:
            pose = transform @ g.transforms[i]
            for j in others:
                d = penetration(g.part_ids[i], pose, g.part_ids[j], g.transforms[j])
                if d > depth:
                    depth, pair = d, [i, j]
        return depth, pair

    if not moving or not others:
        joint["rotation"] = joint["axial"] = dict(status="UNKNOWN", reason="MISSING_MESH", parts=missing)
        return

    # 每个角度从初始位置变换，避免累积误差。仅比较运动组与其余零件。
    step = cfg["rotation_step_deg"]
    maximum = 0.0
    for k in range(math.ceil(360 / step) + 1):
        angle = min(k * step, 360)
        R = Rotation.from_rotvec(np.deg2rad(angle) * direction).as_matrix()
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = center - R @ center
        depth, pair = peak(T)
        maximum = max(maximum, depth)
        if depth > tol:
            joint["rotation"] = dict(status="FAIL", reason="ROTATION_BLOCKED", parts=pair,
                                     first_blocked_deg=angle, last_clear_deg=(k - 1) * step if k else None,
                                     depth_ldu=depth, samples=k + 1)
            break
    else:
        joint["rotation"] = dict(status="PASS", scanned_deg=360, samples=k + 1, max_depth_ldu=maximum)
        if missing:
            joint["rotation"].update(status="UNKNOWN", reason="MISSING_MESH", parts=missing)

    if missing:
        # 已知碰撞仍成立。未见碰撞时，不能排除缺失零件造成干涉或阻挡。
        joint["rotation"]["missing_meshes"] = missing
        joint["axial"] = dict(status="UNKNOWN", reason="MISSING_MESH", parts=missing)
        return

    if k == 0:
        joint["axial"] = dict(status="SKIPPED", reason="INITIAL_INTERFERENCE")
        return

    # 只对直轴与圆孔使用刚性平移。铰链、弹性卡扣不能据此判为可脱出。
    edges = g.edges[joint["edges"]]
    if "clip_edges" in joint:
        joint["reason"] = "UNRESOLVED_CONNECTION"
        joint["axial"] = dict(status="UNKNOWN", reason="CLIP_RETENTION_UNVERIFIED")
        return
    if joint["constraint_status"] != "PASS" or any(connector(g, e, "b")[1] != "axle" for e in edges):
        joint["axial"] = dict(status="UNKNOWN", reason="UNSUPPORTED_RETENTION")
        return

    limits = []
    for e in edges:
        m, s = ("b", "a") if e["b"] in moving else ("a", "b")
        p, _, lp = axis(g, e, m)
        q, _, lq = axis(g, e, s)
        limits.append((lp + lq, float((q - p) @ direction), [int(e[m]), int(e[s])]))

    # 任一原支撑与轴的投影区间失去重叠即停止，不能把更远的障碍算作限位。
    step = cfg["axial_step_ldu"]
    axial = {}
    for name, sign in (("negative", -1), ("positive", 1)):
        loss, support = min((span + sign * gap, parts) for span, gap, parts in limits)
        result = dict(loss_at_ldu=loss, support=support)
        axial[name] = result
        lower = 0.0
        for k in range(1, math.ceil(loss / step) + 1):
            distance = min(k * step, loss)
            T = np.eye(4)
            T[:3, 3] = sign * distance * direction
            depth, pair = peak(T)
            if depth > tol:
                # 在最后一个未超限采样点和首个超限点之间细化，报告区间。
                while distance - lower > 0.01:
                    mid = (lower + distance) / 2
                    T[:3, 3] = sign * mid * direction
                    d, hit = peak(T)
                    if d > tol:
                        distance, depth, pair = mid, d, hit
                    else:
                        lower = mid
                result.update(parts=pair, stop_at_ldu=distance, last_clear_ldu=lower, depth_ldu=depth)
                if distance < loss:
                    result["status"] = "PASS"
                else:
                    result.update(status="UNKNOWN", reason="STOP_AT_SUPPORT_LIMIT")
                break
            lower = distance
        else:
            result.update(status="FAIL", reason="SUPPORT_LOST")
    statuses = {r["status"] for r in axial.values()}
    axial["status"] = "FAIL" if "FAIL" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
    joint["axial"] = axial
