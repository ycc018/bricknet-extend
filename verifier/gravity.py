"""阶段二。用独立的 Bullet 世界检查简单转轴装配在水平面上的静置状态。"""

import math
from functools import lru_cache

import numpy as np
import pybullet as p
from bricknet.collision import data_dir
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation


# LDraw 的 +Y 朝下，1 LDU = 0.4 mm。放大长度和加速度，避免微型几何落入求解器余量。
SCALE = 0.01
DT = 1 / 480
REST_TIME = 0.15


@lru_cache(maxsize=256)
def geometry(stem):
    # BrickNet 的 OBJ 用每个 o 组的面索引列出凸包顶点，支持跨组复用和相对索引。
    vertices, hulls = [], []
    for line in (data_dir() / "cvx" / f"{stem}.cvx.obj").read_text().splitlines():
        if line.startswith("o "):
            hulls.append(set())
        elif line.startswith("v "):
            vertices.append(line.split()[1:])
        elif line.startswith("f "):
            hulls[-1].update(i - 1 if i > 0 else len(vertices) + i for i in map(int, line.split()[1:]))
    xyz = np.array(vertices, dtype=float)
    # 每个凸包按等密度四面体积分。接触水平面只需要零件的外层极点。
    volume, moment = 0.0, np.zeros(3)
    for ids in hulls:
        points = xyz[sorted(ids)]
        # 例如 6632 的共面片可贡献外轮廓，但体积为零。
        if np.linalg.matrix_rank(points - points[0]) < 3:
            continue
        center = points.mean(0)
        faces = points[ConvexHull(points).simplices]
        weights = abs(np.linalg.det(faces - center)) / 6
        volume += weights.sum()
        moment += weights @ ((faces.sum(axis=1) + center) / 4)
    return xyz[ConvexHull(xyz).vertices], volume, moment / volume


def simulate(client, g, report, groups, cfg):
    points, masses, centers = [], [], []
    for stem, pose in zip(report["parts"], g.transforms, strict=True):
        vertices, volume, center = geometry(stem)
        points.append(vertices @ pose[:3, :3].T + pose[:3, 3])
        centers.append(pose[:3, :3] @ center + pose[:3, 3])
        masses.append(volume)
    masses = np.array(masses) / sum(masses)
    centers = np.array(centers)
    com = [np.average(centers[group], axis=0, weights=masses[group]) for group in groups]
    mass = [float(masses[group].sum()) for group in groups]
    joints = report["joints"]
    origins = [com[0]] + [np.array(j["center_ldu"]) for j in joints]
    shapes = []
    for group, origin in zip(groups, origins, strict=True):
        # 只碰水平地面。刚体外凸包与原几何在任意姿态下有相同的最低点和支撑凸包。
        xyz = np.vstack([points[i] for i in group])
        hull = xyz[ConvexHull(xyz).vertices]
        shapes.append(p.createCollisionShape(p.GEOM_MESH, vertices=((hull - origin) * SCALE).tolist(),
                                             physicsClientId=client))

    p.setGravity(0, 9.81 * SCALE / 0.0004, 0, physicsClientId=client)
    p.setPhysicsEngineParameter(fixedTimeStep=DT, numSolverIterations=100, physicsClientId=client)
    plane = p.createCollisionShape(p.GEOM_PLANE, planeNormal=[0, -1, 0], physicsClientId=client)
    floor = p.createMultiBody(0, plane, physicsClientId=client)
    # 将最低点放在地面上方 2 LDU，水平坐标以机架质心为临时原点。
    base = [0, (com[0][1] - max(x[:, 1].max() for x in points) - 2) * SCALE, 0]
    n = len(joints)
    identity = [[0, 0, 0, 1]] * n
    robot = p.createMultiBody(
        baseMass=mass[0], baseCollisionShapeIndex=shapes[0], basePosition=base,
        linkMasses=mass[1:], linkCollisionShapeIndices=shapes[1:], linkVisualShapeIndices=[-1] * n,
        linkPositions=[(o - com[0]) * SCALE for o in origins[1:]], linkOrientations=identity,
        linkInertialFramePositions=[(com[i] - origins[i]) * SCALE for i in range(1, n + 1)],
        linkInertialFrameOrientations=identity, linkParentIndices=[0] * n,
        linkJointTypes=[p.JOINT_REVOLUTE] * n, linkJointAxis=[j["direction"] for j in joints],
        physicsClientId=client)
    for i in range(n):
        p.setJointMotorControl2(robot, i, p.VELOCITY_CONTROL, force=0, physicsClientId=client)

    quiet = 0
    for step in range(1, math.ceil(cfg["settle_timeout_s"] / DT) + 1):
        p.stepSimulation(physicsClientId=client)
        v, w = p.getBaseVelocity(robot, physicsClientId=client)
        links = [p.getLinkState(robot, i, computeLinkVelocity=1, computeForwardKinematics=1,
                                physicsClientId=client) for i in range(n)]
        speed = max(math.hypot(*u) for u in [v] + [link[6] for link in links]) / SCALE
        spin = math.degrees(max(math.hypot(*u) for u in [w] + [link[7] for link in links]))
        if (speed <= cfg["rest_speed_ldu_s"] and spin <= cfg["rest_spin_deg_s"]
                and p.getContactPoints(robot, floor, physicsClientId=client)):
            quiet += 1
            if quiet * DT >= REST_TIME:
                break
        else:
            quiet = 0

    poses = [p.getBasePositionAndOrientation(robot, physicsClientId=client)] + [l[:2] for l in links]
    final = np.array([pose[0] for pose in poses]) / SCALE + com[0] * [1, 0, 1]
    rotations = Rotation.from_quat([pose[1] for pose in poses]).as_matrix()
    for k, group in enumerate(groups):
        for i in group:
            points[i] = (points[i] - com[k]) @ rotations[k].T + final[k]
    # 在真实接触并静止后，以最低几何点对齐 y=0，去掉求解器统一的接触余量。
    floor_y = max(x[:, 1].max() for x in points)
    if quiet * DT >= REST_TIME:
        for x in points:
            x[:, 1] -= floor_y
        final[:, 1] -= floor_y
    stats = dict(settled=quiet * DT >= REST_TIME, elapsed_s=step * DT, speed_ldu_s=speed,
                 step_s=DT, rest_time_s=REST_TIME, timeout_s=cfg["settle_timeout_s"],
                 rest_speed_ldu_s=cfg["rest_speed_ldu_s"], rest_spin_deg_s=cfg["rest_spin_deg_s"],
                 angular_speed_deg_s=spin, tilt_deg=math.degrees(math.acos(np.clip(rotations[0, 1, 1], -1, 1))),
                 center_of_mass_ldu=(mass @ final).tolist(), body_count=len(groups),
                 joint_angles_deg=[math.degrees(p.getJointState(robot, i, physicsClientId=client)[0])
                                   for i in range(n)])
    return points, stats, robot, floor, floor_y, com


def result(status, code, reason, evidence):
    return dict(status=status, code=code, reason=reason, evidence=evidence)


def stability(points, stats, cfg):
    # 水平面上的接触投影，凸包各边的内侧距离取最小值。
    tol = cfg["ground_tolerance_ldu"]
    ids = [i for i, v in enumerate(points) if v[:, 1].max() >= -tol]
    support = np.vstack([points[i][points[i][:, 1] >= -tol][:, [0, 2]] for i in ids])
    stats["part_ids"] = ids
    if np.linalg.matrix_rank(support - support[0]) == 2:
        hull = ConvexHull(support)
        stats["support_polygon_xz_ldu"] = support[hull.vertices].tolist()
        center = np.array(stats["center_of_mass_ldu"])[[0, 2]]
        margin = -max(hull.equations[:, :2] @ center + hull.equations[:, 2])
        stats["support_margin_ldu"] = float(margin)
    # 侧翻接近 90° 时按百分之一度判别，避免静止微振改变故障类别。
    if round(stats["tilt_deg"], 2) >= 90:
        return result("FAIL", "OVERTURNED", "机架相对输入姿态已倾覆。", [stats])
    if stats["tilt_deg"] > cfg["max_tilt_deg"]:
        return result("FAIL", "EXCESSIVE_TILT", "机架静止后的倾角超过允许值。", [stats])
    if "support_margin_ldu" not in stats or abs(margin) <= tol:
        return result("UNKNOWN", "MARGINAL_SUPPORT", "支撑区域退化或重心投影接近边界。", [stats])
    if margin < 0:
        return result("FAIL", "COM_OUTSIDE_SUPPORT", "重心投影位于支撑区域外。", [stats])
    return result("PASS", "OK", "模型在水平面静止，倾角和估计重心投影符合要求。", [stats])


def ground_contact(points, report, cfg):
    count = report["checks"].get("wheel_count", {})
    wheels = set(count.get("detected", [])) | set(count.get("unresolved", []))
    if not wheels:
        return result("UNKNOWN", "NO_WHEEL_TARGET", "没有可测量的轮位。", [])
    tyres = {i: set() for i in wheels}
    for edge in report["connections"]:
        if "tyre" in edge:
            i, j = edge["parts"]
            t = edge["tyre"]
            tyres[j if i == t else i].add(t)

    lowest = [v[v[:, 1].argmax()] for v in points]
    gaps = [0.0 - float(v[1]) for v in lowest]
    tol = cfg["ground_tolerance_ldu"]
    evidence = []
    for i in sorted(wheels):
        # 一体双轮只能借助两只独立轮胎测量，不能把整个支架的最低点算成两个接地点。
        expected = 2 if i in count["paired"] else 1
        surfaces = tyres[i] or {i}
        if i in count["unresolved"] or len(surfaces) != expected:
            evidence.append(dict(part_ids=[i], status="UNKNOWN", code="WHEEL_SURFACE_UNRESOLVED"))
            continue
        for t in sorted(surfaces):
            touching = gaps[t] <= tol
            evidence.append(dict(part_ids=sorted({i, t}), wheel_id=i, surface_id=t,
                                 gap_ldu=gaps[t], lowest_point_ldu=lowest[t].tolist(),
                                 status="PASS" if touching else "FAIL", code="OK" if touching else "WHEEL_LIFTED"))

    chassis = set(range(len(points))) - wheels - set().union(*tyres.values())
    if chassis:
        gap = min(gaps[i] for i in chassis)
        if gap <= tol:
            code = "CHASSIS_GROUNDED"
            ids = sorted(i for i in chassis if gaps[i] <= tol)
        elif gap < cfg["min_clearance_ldu"]:
            code = "LOW_CLEARANCE"
            ids = sorted(i for i in chassis if gaps[i] < cfg["min_clearance_ldu"])
        else:
            code = "OK"
            ids = sorted(i for i in chassis if gaps[i] <= gap + tol)
        evidence.append(dict(part_ids=ids, clearance_ldu=gap, required_clearance_ldu=cfg["min_clearance_ldu"],
                             status="PASS" if code == "OK" else "FAIL", code=code))
    else:
        evidence.append(dict(status="UNKNOWN", code="NO_CHASSIS"))

    for code, reason in (("CHASSIS_GROUNDED", "非轮件接触地面。"),
                         ("LOW_CLEARANCE", "底盘最小离地间隙不足。"),
                         ("WHEEL_LIFTED", "存在未接地的轮位。"),
                         ("WHEEL_SURFACE_UNRESOLVED", "部分轮位无法独立测量接地高度。"),
                         ("NO_CHASSIS", "没有可独立测量间隙的非轮件。")):
        for detail in evidence:
            if detail["code"] == code:
                return result(detail["status"], code, reason, evidence)
    return result("PASS", "OK", "已识别轮位均在接地容差内，未发现非轮件间隙不足。", evidence)


def gravity_checks(g, report, cfg, *, roll=False):
    client = p.connect(p.DIRECT)
    try:
        stable, ground, *scene = settle(client, g, report, cfg)
        results = dict(stability=stable, ground_contact=ground)
        if roll:
            for name, check in (("stability", stable), ("ground_contact", ground)):
                if check["status"] != "PASS":
                    results["straight_roll"] = result("SKIPPED", "ROLL_PREREQUISITE",
                                                      "静置或接地未通过，跳过推行。",
                                                      [dict(depends_on=name, code=check["code"])])
                    break
            else:
                results["straight_roll"] = straight_roll(client, *scene, report, stable, ground, cfg)
        return results
    finally:
        p.disconnect(physicsClientId=client)


def settle(client, g, report, cfg):
    checks = report["checks"]
    joints = report["joints"]
    for key, name in (("connectivity", "connectivity"), ("duplicates", "duplicate"),
                      ("static_collision", "static_collision"), ("fixed_fit", "mount"),
                      ("clip_fit", "mount"), ("bearing_fit", "mount")):
        if key in checks and checks[key]["status"] == "FAIL":
            cause = dict(depends_on=name)
            if key == "static_collision":
                hit = max(checks[key]["collisions"], key=lambda c: c["excess_ldu"])
                cause.update(part_ids=hit["parts"], penetration_ldu=hit["depth_ldu"])
            elif key == "duplicates":
                cause["part_ids"] = checks[key]["pairs"][0]
            elif key == "connectivity":
                cause["component_count"] = len(checks[key]["components"])
            blocked = result("SKIPPED", "INVALID_ASSEMBLY", "前置结构检查失败，跳过重力仿真。",
                             [cause])
            return blocked, blocked
    missing = checks["static_collision"]["missing_meshes"]
    if missing:
        blocked = result("UNKNOWN", "MISSING_MESH", "缺少碰撞网格，无法估计质量和接触。", [dict(part_ids=missing)])
        return blocked, blocked
    for k, j in enumerate(joints):
        for key, name in (("constraint_status", "rotation"), ("rotation", "sweep"), ("axial", "retention")):
            status = j[key] if key == "constraint_status" else j[key]["status"]
            if status == "FAIL":
                blocked = result("SKIPPED", "INVALID_JOINT", "关节约束、净空或限位检查失败，跳过重力仿真。",
                                 [dict(target_id=f"axis_{k}", depends_on=name)])
                return blocked, blocked
    moving = [j["moving"] for j in joints if j["constraint_status"] == "PASS"]
    base = [b for b in report["bodies"] if b not in moving]
    if (checks["mechanism"]["unknown_edges"] or checks.get("bearing_fit", {}).get("status") == "UNKNOWN"
            or len(moving) != len(joints) or len(base) != 1 or len(report["bodies"]) != len(moving) + 1):
        unresolved = sorted({i for k in checks["mechanism"]["unknown_edges"] for i in report["connections"][k]["parts"]})
        blocked = result("UNKNOWN", "UNRESOLVED_BODIES", "无法将装配可靠划分为机架与独立轴。",
                         [dict(body_count=len(report["bodies"]), joint_count=len(joints), part_ids=unresolved)])
        return blocked, blocked

    groups = base + moving
    points, stats, robot, floor, floor_y, com = simulate(client, g, report, groups, cfg)
    assumptions = dict(assumed_retained_axes=[f"axis_{k}" for k, j in enumerate(joints)
                                               if j["axial"]["status"] == "UNKNOWN"],
                       rigid_composite_ids=checks["mechanism"].get("integrated_wheels", []))
    stats.update(assumptions, max_tilt_deg=cfg["max_tilt_deg"], ground_tolerance_ldu=cfg["ground_tolerance_ldu"])
    if not stats["settled"]:
        return (result("UNKNOWN", "SETTLE_TIMEOUT", "仿真时限内未连续静止，无法确认最终姿态。", [stats]),
                result("SKIPPED", "NOT_SETTLED", "缺少静止姿态，跳过接地检查。", [dict(depends_on="stability")]))
    ground = ground_contact(points, report, cfg)
    ground["evidence"].append(dict(**assumptions, ground_tolerance_ldu=cfg["ground_tolerance_ldu"]))
    return stability(points, stats, cfg), ground, robot, floor, floor_y, groups, com


def _roll_frame(client, robot, centers, floor_y, step):
    """Read COM poses in LDraw axes, with the same floor offset used in settle()."""
    poses = [p.getBasePositionAndOrientation(robot, physicsClientId=client)]
    poses += [p.getLinkState(robot, i, computeForwardKinematics=1, physicsClientId=client)[:2]
              for i in range(len(centers)-1)]
    offset = [centers[0][0], -floor_y, centers[0][2]]
    return dict(t=step*DT, poses=[
        np.concatenate((np.asarray(xyz)/SCALE + offset, q)).round(9).tolist()
        for xyz, q in poses
    ])


def straight_roll(client, robot, floor, floor_y, groups, centers, report, stable, ground, cfg):
    """给机架一次初速度，车轴保持无电机驱动。按轮面比较位移与有符号滚动弧长。"""
    joints = report["joints"]
    targets = {w: k for k, j in enumerate(joints) for w in j["wheels"] if w in j["moving"]}
    surfaces = [e for e in ground["evidence"] if "surface_id" in e]
    missing = sorted({e["wheel_id"] for e in surfaces} - targets.keys())
    if missing:
        return result("UNKNOWN", "ROLL_AXIS_UNRESOLVED", "轮位缺少可独立转动的关节。", [dict(part_ids=missing)])

    start, q = p.getBasePositionAndOrientation(robot, physicsClientId=client)
    initial = Rotation.from_quat(q)
    indices = [targets[e["wheel_id"]] for e in surfaces]
    axes = initial.apply([joints[i]["direction"] for i in indices])
    down = np.array([0., 1., 0.])
    forward = np.cross(down, axes[0])
    if np.linalg.norm(forward) < 1e-6:
        return result("UNKNOWN", "ROLL_DIRECTION_UNRESOLVED", "竖直轮轴无法确定水平推行方向。", surfaces)
    forward /= np.linalg.norm(forward)
    if forward[np.argmax(abs(forward))] < 0:
        forward *= -1
    lateral = np.cross(forward, down)
    projection = axes @ lateral
    errors = np.degrees(np.arccos(np.clip(abs(projection), 0, 1)))
    if max(errors) > cfg["axis_angle_tolerance_deg"] + 1e-4:
        return result("FAIL", "ROLL_AXES_MISALIGNED", "轮轴无法沿同一水平行进方向滚动。",
                      [dict(part_ids=e["part_ids"], target_id=f"axis_{i}", angle_error_deg=float(a))
                       for i, e, a in zip(indices, surfaces, errors) if a > cfg["axis_angle_tolerance_deg"] + 1e-4])

    # 取静置时轴心至实际支撑面的高度作为有效半径，两侧反向的轴统一转向符号。
    heights = [-p.getLinkState(robot, i, physicsClientId=client)[4][1] / SCALE for i in indices]
    radii = np.array(heights) + floor_y
    previous = np.radians(stable["evidence"][0]["joint_angles_deg"])[indices]
    angles = np.zeros(len(indices))
    mismatch = np.zeros(len(indices))
    distance = travel = drift = yaw = tilt = 0.
    # Sample the same run for playback. Never reset the world or infer spin from speed.
    steps = math.ceil(cfg["roll_duration_s"] / DT)
    stride = max(8, math.ceil(steps / 60))
    frames = [_roll_frame(client, robot, centers, floor_y, 0)]
    p.resetBaseVelocity(robot, linearVelocity=forward * cfg["roll_speed_ldu_s"] * SCALE, physicsClientId=client)
    for step in range(1, steps + 1):
        p.stepSimulation(physicsClientId=client)
        position, q = p.getBasePositionAndOrientation(robot, physicsClientId=client)
        displacement = (np.array(position) - start) / SCALE
        rotation = Rotation.from_quat(q)
        heading = (rotation * initial.inv()).apply(forward)
        drift = max(drift, abs(float(displacement @ lateral)))
        yaw = max(yaw, abs(math.degrees(math.atan2(heading @ lateral, heading @ forward))))
        tilt = max(tilt, math.degrees(math.acos(np.clip(rotation.as_matrix()[1, 1], -1, 1))))
        dx = float(displacement @ forward) - distance
        distance += dx
        travel += abs(dx)
        current = np.array([s[0] for s in p.getJointStates(robot, indices, physicsClientId=client)])
        delta = (current - previous) * np.sign(projection)
        previous = current
        angles += delta
        mismatch += abs(dx - delta * radii)
        chassis_hit = any(c[3] not in indices and c[9] > 0 for c in
                          p.getContactPoints(robot, floor, physicsClientId=client))
        if step % stride == 0 or step == steps or tilt > cfg["max_tilt_deg"] or chassis_hit:
            frames.append(_roll_frame(client, robot, centers, floor_y, step))
        if tilt > cfg["max_tilt_deg"] or chassis_hit:
            break

    trajectory = dict(groups=[dict(parts=list(map(int, parts)), origin=com.tolist())
                              for parts,com in zip(groups, centers, strict=True)], frames=frames)
    summary = dict(forward=forward.tolist(), trajectory=trajectory, initial_speed_ldu_s=cfg["roll_speed_ldu_s"],
                   elapsed_s=step * DT, distance_ldu=distance, max_lateral_ldu=drift, max_yaw_deg=yaw,
                   max_tilt_deg=tilt, assumed_retained_axes=stable["evidence"][0]["assumed_retained_axes"])
    evidence = [summary]
    for n, i in enumerate(indices):
        arc = float(angles[n] * radii[n])
        slip = min(1., float(mismatch[n]) / max(travel, abs(arc), 1e-9))
        code = "OK"
        if abs(angles[n]) < 1e-4:
            code = "WHEEL_NOT_TURNING"
        elif slip > cfg["max_slip_ratio"]:
            code = "WHEEL_SLIP"
        evidence.append(dict(part_ids=surfaces[n]["part_ids"], target_id=f"axis_{i}",
                             radius_ldu=float(radii[n]), rotation_deg=math.degrees(angles[n]),
                             arc_ldu=arc, slip_ratio=slip, status="PASS" if code == "OK" else "FAIL", code=code))
    for failed, code, reason in (
            (tilt > cfg["max_tilt_deg"], "ROLL_UNSTABLE", "推行中机架倾角超限。"),
            (chassis_hit, "ROLL_CHASSIS_CONTACT", "推行中非轮组刚体触地。"),
            (distance < cfg["min_roll_distance_ldu"], "ROLL_TOO_SHORT", "前进距离不足。"),
            (drift > cfg["max_lateral_ldu"], "LATERAL_DRIFT", "推行中横向偏移超限。"),
            (yaw > cfg["max_yaw_deg"], "YAW_EXCEEDED", "推行中机架偏航超限。"),
            (any(e.get("code") == "WHEEL_NOT_TURNING" for e in evidence), "WHEEL_NOT_TURNING", "存在未转动的轮位。"),
            (any(e.get("code") == "WHEEL_SLIP" for e in evidence), "WHEEL_SLIP", "轮面弧长与车身位移偏差超限。")):
        if failed:
            return result("FAIL", code, reason, evidence)
    return result("PASS", "OK", "水平推行距离、轮位转动、滑移、偏航和姿态均在筛查范围内。", evidence)
