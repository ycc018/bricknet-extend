"""独立关节的刚体运动采样，长度为 LDU。"""

import math

import numpy as np
from bricknet import load_connectors
from bricknet.collision import penetration
from scipy.spatial.transform import Rotation

from .constraints import axis, axis_errors, connector, misaligned
from .topology import DEPTH_EPS_LDU


def wheel_pin_direction(g, part, polarity, line):
    # 用同一零件上 3 型接口的基准面匹配线段端点，排除普通杆和卡扣。
    center, direction, length = line
    for frame in load_connectors()[g.part_ids[part]].get(("3", polarity), ()):
        world = g.transforms[part] @ frame
        outward = -world[:3, 1]
        if (np.allclose(abs(outward @ direction), 1.0) and
                np.linalg.norm(world[:3, 3] + length * outward - center) <= DEPTH_EPS_LDU):
            return outward
    return None


def wheel_clip_fit(g, edge, cfg, missing):
    # BrickNet 将 clip 放在 a 端，bar 放在 b 端。
    rim, holder = int(edge["a"]), int(edge["b"])
    clip_line, bar_line = axis(g, edge, "a"), axis(g, edge, "b")
    clip, _, half_clip = clip_line
    bar, _, half_bar = bar_line
    rim_direction = wheel_pin_direction(g, rim, "on", clip_line)
    outward = wheel_pin_direction(g, holder, "in", bar_line)
    if rim_direction is None or outward is None or half_clip > half_bar:
        return None
    angle, offset = axis_errors([clip_line, bar_line])
    if rim_direction @ outward < 0 or misaligned(angle, offset, cfg):
        return None

    # 以轮架的 3 型接口确定朝外方向，左右轮的 bar 坐标轴可能同向。
    shift = float((clip - bar) @ outward)
    inner = half_bar - half_clip + shift
    outer = half_bar - half_clip - shift
    overhang = max(0.0, -inner, -outer)
    result = dict(inner_margin_ldu=inner, outer_margin_ldu=outer,
                  overlap_ldu=max(0.0, 2 * half_clip - overhang), clip_length_ldu=2 * half_clip,
                  overhang_ldu=overhang)
    if overhang > cfg["clip_overhang_tolerance_ldu"] + DEPTH_EPS_LDU:
        result.update(status="FAIL", reason="CLIP_NOT_SEATED")
        return result
    result["status"] = "PASS"
    if rim in missing or holder in missing:
        result["pull"] = dict(status="UNKNOWN", reason="MISSING_MESH")
        return result

    # 只测轮毂与轮架本身，避免把轮胎或车身碰撞当作卡扣阻力。
    # 沿轮销拉到几何重叠消失，记录相对初态的穿透变化，不推算拔出力。
    pose = g.transforms[rim].copy()
    loss = half_bar + half_clip - shift
    # 轮销端部窄，单独加密拔出路径，避免直接跨过凸缘。
    step = min(cfg["axial_step_ldu"], 0.25)
    depths = []
    for k in range(math.ceil(loss / step) + 1):
        distance = min(k * step, loss)
        pose[:3, 3] = g.transforms[rim, :3, 3] + distance * outward
        depths.append(penetration(g.part_ids[rim], pose, g.part_ids[holder], g.transforms[holder]))
    peak = max(depths)
    result["pull"] = dict(direction=outward.tolist(), loss_at_ldu=loss, samples=len(depths), step_ldu=step,
                          initial_depth_ldu=depths[0], peak_depth_ldu=peak,
                          peak_at_ldu=min(depths.index(peak) * step, loss), rise_ldu=peak - depths[0])
    for k, d in enumerate(depths):
        if d > depths[0] + DEPTH_EPS_LDU:
            result["pull"].update(observation="DEPTH_RISE", first_rise_ldu=min(k * step, loss),
                                  last_clear_ldu=(k - 1) * step)
            break
    else:
        result["pull"]["observation"] = "NO_DEPTH_RISE"
    return result


def contact_interval(g, pair, direction, stop, step):
    """沿同一路径回查限位零件对首次可测穿透的位移区间。"""
    i, j = pair
    pose = g.transforms[i].copy()

    def touching(distance):
        pose[:3, 3] = g.transforms[i, :3, 3] + distance * direction
        return penetration(g.part_ids[i], pose, g.part_ids[j], g.transforms[j]) > DEPTH_EPS_LDU

    if touching(0):
        return [0.0, 0.0]
    low, high = 0.0, stop
    for k in range(1, math.ceil(stop / step)):
        distance = k * step
        if touching(distance):
            high = distance
            break
        low = distance
    while high - low > 0.01:
        mid = (low + high) / 2
        if touching(mid):
            high = mid
        else:
            low = mid
    return [low, high]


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
            reason = "INITIAL_INTERFERENCE" if k == 0 else "ROTATION_BLOCKED"
            joint["rotation"] = dict(status="FAIL", reason=reason, parts=pair,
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

    if k == 0:
        joint["axial"] = dict(status="SKIPPED", reason="INITIAL_INTERFERENCE")
        return
    if missing:
        joint["axial"] = dict(status="UNKNOWN", reason="MISSING_MESH", parts=missing)
        return

    # 直轴和销都可以测量沿孔轴线的几何阻挡。销的弹性保持能力单独留待复核。
    edges = g.edges[joint["edges"]]
    if "clip_edges" in joint:
        joint["reason"] = "UNRESOLVED_CONNECTION"
        joint["axial"] = dict(status="UNKNOWN", reason="CLIP_RETENTION_UNVERIFIED")
        return
    kinds = {connector(g, e, "b")[1] for e in edges}
    if joint["constraint_status"] != "PASS" or kinds not in ({"axle"}, {"pin"}, {"bar"}):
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
        loss, support = min((max(0.0, span + sign * gap), parts) for span, gap, parts in limits)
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
                    result["contact_interval_ldu"] = contact_interval(g, pair, sign * direction, distance, step)
                else:
                    result.update(status="UNKNOWN", reason="STOP_AT_SUPPORT_LIMIT")
                break
            lower = distance
        else:
            if kinds in ({"pin"}, {"bar"}):
                result.update(status="UNKNOWN", reason="PIN_OPEN_PATH" if kinds == {"pin"} else "JOURNAL_OPEN_PATH")
            else:
                result.update(status="FAIL", reason="SUPPORT_LOST")
    if kinds in ({"pin"}, {"bar"}):
        axial.update(status="UNKNOWN", reason="PIN_RETENTION_UNVERIFIED" if kinds == {"pin"}
                     else "JOURNAL_RETENTION_UNVERIFIED")
        joint["axial"] = axial
        return
    statuses = {r["status"] for r in axial.values()}
    axial["status"] = "FAIL" if "FAIL" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
    if axial["status"] == "PASS":
        # 只累加两侧几何接触位移，不把允许穿透的距离计入游隙。
        low, high = [sum(bounds) for bounds in zip(axial["negative"]["contact_interval_ldu"],
                                                    axial["positive"]["contact_interval_ldu"])]
        axial.update(axial_play_ldu=(low + high) / 2, play_interval_ldu=[low, high])
        if high > cfg["max_axial_play_ldu"]:
            reason = "EXCESSIVE_AXIAL_PLAY" if low > cfg["max_axial_play_ldu"] else "AXIAL_PLAY_AT_LIMIT"
            axial.update(status="UNKNOWN", reason=reason)
    joint["axial"] = axial
