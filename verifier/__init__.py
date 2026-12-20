"""第一阶段验证器。入口接受单个平铺 LDraw 模型的文本。"""

import math
from pathlib import Path

import yaml

from .constraints import constraints
from .motion import scan
from .topology import parse_model, topology


DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")


def summarize(statuses):
    if "FAIL" in statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "UNKNOWN"


def verify(text, *, required_wheels=None, config=DEFAULT_CONFIG):
    cfg = yaml.safe_load(Path(config).read_text(encoding="utf-8"))
    for key, value in cfg.items():
        if not math.isfinite(value) or value < 0 or ("step" in key and value == 0):
            raise ValueError(f"无效参数 {key}={value}")
    if cfg["rotation_step_deg"] >= 360:
        raise ValueError("旋转步长必须小于 360°")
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
    bodies, connections, unknown, invalid, joints = constraints(g, cfg, wheels)
    report["checks"]["fixed_fit"] = dict(status="FAIL" if invalid else "PASS", invalid_edges=invalid)
    report.update(parts=models, bodies=bodies, connections=connections, joints=joints)

    wheel_scope = bool(wheels or integrated or required_wheels)
    for joint in joints:
        joint["target"] = not wheel_scope or bool(joint["wheels"])
        if joint["constraint_status"] == "FAIL" or "moving" not in joint:
            joint["rotation"] = joint["axial"] = dict(status="SKIPPED", reason=joint["reason"])
        else:
            # 即使卡扣约束未知，仍可记录绕候选轴的几何净空，不能据此判可转。
            scan(g, joint, cfg, missing)
        joint["status"] = summarize({
            joint["constraint_status"], joint["rotation"]["status"], joint["axial"]["status"]
        })

    mechanism = dict(scope="wheels" if wheel_scope else "all", unknown_edges=unknown)
    statuses = {j["status"] for j in joints if j["target"]}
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
