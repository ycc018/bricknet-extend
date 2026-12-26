"""独立轴、重力、滚动及外观验证器。入口接受单个平铺 LDraw 模型的文本。"""

import math
from pathlib import Path
from typing import NamedTuple

import yaml

from .constraints import constraints
from .gravity import gravity_checks
from .mesh_paths import mesh_paths
from .motion import scan, wheel_clip_fit
from .topology import parse_model, placements, topology
from .visual import visual_checks

DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")


def summarize(statuses):
    if "FAIL" in statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "UNKNOWN"


def load_config(config=DEFAULT_CONFIG):
    cfg = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if Path(config) != DEFAULT_CONFIG:
        overrides = yaml.safe_load(Path(config).read_text(encoding="utf-8"))
        for key, value in overrides.items():
            if key not in cfg:
                raise ValueError(f"未识别的验证参数 {key}")
            cfg[key] = value
    for key, value in cfg.items():
        if not math.isfinite(value) or value < 0 or ("step" in key and value == 0):
            raise ValueError(f"无效参数 {key}={value}")
    if cfg["rotation_step_deg"] >= 360:
        raise ValueError("旋转步长必须小于 360°")
    if cfg["min_cross_engagement_ratio"] > 1:
        raise ValueError("十字孔最小插入比例不能超过 1")
    if cfg["settle_timeout_s"] == 0 or cfg["max_tilt_deg"] > 90:
        raise ValueError("静置时限必须大于 0，最大倾角不能超过 90°")
    if not cfg["roll_speed_ldu_s"] or not cfg["roll_duration_s"] or cfg["max_slip_ratio"] > 1:
        raise ValueError("滚动初速度、时长必须为正，滑移率上限不能超过 1")
    if not 0 < cfg["min_body_visibility"] <= 1 or not 0.5 <= cfg["min_body_color_share"] < 1:
        raise ValueError("车身可见占比应在 (0, 1]，主色占比阈值应在 [0.5, 1)")
    return cfg


class Assembly(NamedTuple):
    checks: dict
    models: list[str]
    wheels: set[int]
    integrated: list[int]
    missing: list[int]
    bodies: list[list[int]]
    connections: list[dict]
    unknown: list[int]
    joints: list[dict]


@mesh_paths()
def inspect_assembly(g, cfg, required_wheels, *, depth_at=None) -> Assembly:
    """共用连接恢复与分类容差。试装可缓存网格穿透深度，不能缓存连接判定。"""
    models, checks, wheels, integrated, missing = topology(g, required_wheels)
    bodies, connections, unknown, fixed_fit, joints = constraints(g, cfg, wheels, integrated)
    checks.update(placements(g, models, bodies, connections, missing, cfg, depth_at=depth_at))
    checks["fixed_fit"] = fixed_fit
    return Assembly(checks, models, wheels, integrated, missing, bodies, connections, unknown, joints)


@mesh_paths()
def verify(text, *, required_wheels=None, config=DEFAULT_CONFIG, gravity=False, roll=False,
           visual=None, views_dir=None):
    cfg = load_config(config)
    if required_wheels is not None and required_wheels < 0:
        raise ValueError("要求的车轮数不能为负数")

    g, parsed = parse_model(text)
    report = dict(config=cfg, checks={"parse": parsed})
    if g is None:
        report["status"] = parsed["status"]
        report["checks"]["mechanism"] = dict(status="SKIPPED", reason=parsed["reason"])
        if gravity or roll:
            for name in (["stability", "ground_contact", "straight_roll"] if roll else ["stability", "ground_contact"]):
                report["checks"][name] = dict(status="SKIPPED", code="PARSE_REQUIRED", reason=parsed["reason"])
        for name in visual or {}:
            report["checks"][name] = dict(status="SKIPPED", code="PARSE_REQUIRED", reason=parsed["reason"])
        return report

    assembly = inspect_assembly(g, cfg, required_wheels)
    wheels, integrated = assembly.wheels, assembly.integrated
    joints, connections = assembly.joints, assembly.connections
    report["checks"].update(assembly.checks)
    report.update(parts=assembly.models, bodies=assembly.bodies, connections=connections, joints=joints)
    bearings = [i for i, edge in enumerate(connections) if "bearing_fit" in edge]
    if bearings:
        states = {connections[i]["bearing_fit"]["status"] for i in bearings}
        report["checks"]["bearing_fit"] = dict(status=summarize(states), edges=bearings)

    # 错位较大时铰链边会消失，仍可从 clip/bar 和零件自身的接口检查套入量。
    tested, unseated = [], []
    for idx, edge in enumerate(connections):
        if edge["subtypes"] != ["clip", "bar"] or edge["parts"][0] not in wheels:
            continue
        fit = wheel_clip_fit(g, g.edges[idx], cfg, assembly.missing)
        if fit is not None:
            edge["clip_fit"] = fit
            tested.append(idx)
            if fit["status"] == "FAIL":
                unseated.append(idx)
    if tested:
        report["checks"]["clip_fit"] = dict(status="FAIL" if unseated else "PASS",
                                             edges=tested, invalid_edges=unseated)

    wheel_scope = bool(wheels or integrated or required_wheels)
    for joint in joints:
        joint["target"] = not wheel_scope or bool(joint["wheels"])
        if joint["constraint_status"] == "FAIL" or "shallow_edges" in joint or "moving" not in joint:
            joint["rotation"] = joint["axial"] = dict(status="SKIPPED", reason=joint["reason"])
        else:
            # 即使卡扣约束未知，仍可记录绕候选轴的几何净空，不能据此判可转。
            scan(g, joint, cfg, assembly.missing)
            if any(i in unseated for i in joint.get("clip_edges", [])):
                joint["reason"] = "CLIP_NOT_SEATED"
                joint["axial"] = dict(status="FAIL", reason="CLIP_NOT_SEATED")
        joint["status"] = summarize({
            joint["constraint_status"], joint["rotation"]["status"], joint["axial"]["status"]
        })

    mechanism = dict(scope="wheels" if wheel_scope else "all", unknown_edges=assembly.unknown)
    statuses = {j["status"] for j in joints if j["target"]}
    if unseated:
        statuses.add("FAIL")
    if integrated or (assembly.unknown and not wheel_scope):
        statuses.add("UNKNOWN")
    if not any(j["target"] for j in joints):
        mechanism["reason"] = "NO_IDENTIFIED_PIVOT"
        statuses.add("UNKNOWN" if assembly.unknown or integrated or wheels else "FAIL")
    if wheel_scope:
        mechanism["integrated_wheels"] = integrated
        assigned = {i for j in joints for i in j["wheels"]}
        if wheels - assigned:
            mechanism["unassigned_wheels"] = sorted(wheels - assigned)
            statuses.add("UNKNOWN")

    mechanism["status"] = summarize(statuses)
    report["checks"]["mechanism"] = mechanism
    if gravity or roll:
        report["checks"].update(gravity_checks(g, report, cfg, roll=roll))
    if visual:
        report["checks"].update(visual_checks(g, report, visual, views_dir))
    report["status"] = summarize({check["status"] for check in report["checks"].values()})
    return report
