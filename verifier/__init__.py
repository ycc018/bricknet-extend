"""第一阶段验证器。入口接受单个平铺 LDraw 模型的文本。"""

import math
from pathlib import Path

import yaml

from .constraints import constraints
from .motion import scan, wheel_clip_fit
from .topology import parse_model, topology


DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")


def summarize(statuses):
    if "FAIL" in statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "UNKNOWN"


def verify(text, *, required_wheels=None, config=DEFAULT_CONFIG):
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
    if required_wheels is not None and required_wheels < 0:
        raise ValueError("要求的车轮数不能为负数")

    g, parsed = parse_model(text)
    report = dict(config=cfg, checks={"parse": parsed})
    if g is None:
        report["status"] = parsed["status"]
        report["checks"]["mechanism"] = dict(status="SKIPPED", reason=parsed["reason"])
        return report

    models, checks, wheels, integrated, missing = topology(g, cfg, required_wheels)
    report["checks"].update(checks)
    bodies, connections, unknown, fixed_fit, joints = constraints(g, cfg, wheels)
    report["checks"]["fixed_fit"] = fixed_fit
    report.update(parts=models, bodies=bodies, connections=connections, joints=joints)

    # 索引连接证据，不对已有连接的穿插自动豁免。
    body = {i: k for k, group in enumerate(bodies) for i in group}
    links = {}
    for idx, edge in enumerate(connections):
        links.setdefault(tuple(sorted(edge["parts"])), []).append(idx)
    for hit in checks["static_collision"]["collisions"]:
        i, j = hit["parts"]
        indices = links.get((i, j), [])
        hit.update(models=[models[i], models[j]], same_body=body[i] == body[j],
                   edges=indices, connection_kinds=sorted({connections[n]["kind"] for n in indices}),
                   duplicate=[i, j] in checks["duplicates"]["pairs"],
                   excess_ldu=hit["depth_ldu"] - cfg["static_tolerance_ldu"])

    # 错位较大时铰链边会消失，仍可从 clip/bar 和零件自身的接口检查套入量。
    tested, unseated = [], []
    for idx, edge in enumerate(connections):
        if edge["subtypes"] != ["clip", "bar"] or edge["parts"][0] not in wheels:
            continue
        fit = wheel_clip_fit(g, g.edges[idx], cfg, missing)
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
            scan(g, joint, cfg, missing)
            if any(i in unseated for i in joint.get("clip_edges", [])):
                joint["reason"] = "CLIP_NOT_SEATED"
                joint["axial"] = dict(status="FAIL", reason="CLIP_NOT_SEATED")
        joint["status"] = summarize({
            joint["constraint_status"], joint["rotation"]["status"], joint["axial"]["status"]
        })

    mechanism = dict(scope="wheels" if wheel_scope else "all", unknown_edges=unknown)
    statuses = {j["status"] for j in joints if j["target"]}
    if unseated:
        statuses.add("FAIL")
    if integrated or (unknown and not wheel_scope):
        statuses.add("UNKNOWN")
    if not any(j["target"] for j in joints):
        mechanism["reason"] = "NO_IDENTIFIED_PIVOT"
        statuses.add("UNKNOWN" if unknown or integrated else "FAIL")
    if wheel_scope:
        assigned = {i for j in joints for i in j["wheels"]}
        if wheels - assigned:
            mechanism["unassigned_wheels"] = sorted(wheels - assigned)
            statuses.add("UNKNOWN")

    mechanism["status"] = summarize(statuses)
    report["checks"]["mechanism"] = mechanism
    report["status"] = summarize({check["status"] for check in report["checks"].values()})
    return report
