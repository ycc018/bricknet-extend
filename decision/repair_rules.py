"""阶段一诊断。只读同一版本的 verifier.verify 报告，不执行动作或改写检查状态。"""
from math import isfinite

import bricknet as bn
from verifier import summarize

from .mechanical_features import wheel_sets
from .scope import targets


def _status(value):
    if value not in ("PASS", "FAIL", "UNKNOWN", "SKIPPED"):
        raise ValueError("阶段一检查状态无效")
    return value


def _pair(ids, n):
    if (not isinstance(ids, (list, tuple)) or len(ids) != 2 or ids[0] == ids[1]
            or any(type(i) is not int or not 0 <= i < n for i in ids)):
        raise ValueError("碰撞证据中的实例编号无效")
    return tuple(sorted(ids))


def _names(report):
    catalog = bn.load_catalog()
    return [catalog.id_to_name[catalog.stem_to_id[s]] if s in catalog.stem_to_id else ""
            for s in report["parts"]]


def diagnose(report):
    """本函数保留检查路径。碰撞以无序实例对为单位，其他失败保留关节或边的定位。"""
    checks = report["checks"]
    status = summarize({_status(c["status"]) for c in checks.values()})
    if status != report["status"]:
        raise ValueError("总状态与检查项不一致")
    findings, pending, scopes = [], [], []
    result = dict(status=status, findings=findings, pending=pending, scopes=scopes)

    def issue(code, path, **details):
        findings.append(dict(code=code, sources=[path], **details))

    def wait(path, check):
        if _status(check["status"]) in ("UNKNOWN", "SKIPPED"):
            pending.append(dict(source=path, status=check["status"], reason=check.get("reason", path)))

    if checks["parse"]["status"] != "PASS":
        if checks["parse"]["status"] == "FAIL":
            issue(checks["parse"]["reason"], "checks.parse")
        for name, check in checks.items():
            wait("checks." + name, check)
        return result

    n = len(report["parts"])
    if n != checks["parse"]["parts"]:
        raise ValueError("报告中的零件数量不一致")
    roles = _names(report)
    for edge in report["connections"]:
        _pair(edge["parts"], n)
    wheels, _ = wheel_sets(roles, report["connections"])
    tyres = {tyre for _, tyre, _ in wheels}
    contacts = {}
    for name, field in (("duplicates", "pairs"), ("static_collision", "collisions")):
        c = checks[name]
        if bool(c[field]) != (c["status"] == "FAIL"):
            raise ValueError("冲突证据与状态不符")
        for i, item in enumerate(c[field]):
            pair = _pair(item if name == "duplicates" else item["parts"], n)
            f = contacts.setdefault(pair, dict(code=name.upper(), sources=[]))
            f["sources"].append(f"checks.{name}.{field}[{i}]")
            if name == "duplicates":
                f["code"] = "DUPLICATE"
            else:
                f["depth_ldu"] = item["depth_ldu"]
    for name, c in checks.items():
        if name == "mechanism":
            continue
        path = f"checks.{name}"
        wait(path, c)
        if c["status"] != "FAIL" or name in ("duplicates", "static_collision"):
            continue
        if name in ("fixed_fit", "clip_fit") and c["invalid_edges"]:
            for idx in c["invalid_edges"]:
                edge = report["connections"][idx]
                reason = "CLIP_NOT_SEATED" if name == "clip_fit" else edge.get("reason", name.upper())
                issue(reason, f"connections[{idx}]", parts=list(edge["parts"]))
        else:
            issue(c.get("reason", name.upper()), path)
    static = checks["static_collision"]
    if static.get("missing_meshes") and static["status"] == "FAIL":
        pending.append(dict(source="checks.static_collision.missing_meshes",
                            status="UNKNOWN", reason="MISSING_MESH"))
    mechanical_failure = checks.get("clip_fit", {}).get("status") == "FAIL"
    mechanical_pending = False
    for i, joint in enumerate(report["joints"]):
        if not joint["target"]:
            continue
        path = f"joints[{i}]"
        constraint = dict(status=joint["constraint_status"], reason=joint.get("reason", "CONSTRAINT"))
        rotation, axial = joint["rotation"], joint["axial"]
        states = {_status(c["status"]) for c in (constraint, rotation, axial)}
        if summarize(states) != joint["status"]:
            raise ValueError("关节总状态与子项不一致")
        mechanical_failure |= joint["status"] == "FAIL"
        mechanical_pending |= joint["status"] == "UNKNOWN"
        wait(path + ".constraint_status", constraint)
        wait(path + ".rotation", rotation)
        wait(path + ".axial", axial)
        if constraint["status"] == "FAIL":
            # 固定边的配合错误同时出现在关节上，保留边级定位。
            if not (constraint["reason"] == "CROSS_MISALIGNED" and checks["fixed_fit"]["status"] == "FAIL"):
                issue(constraint["reason"], path + ".constraint_status", joint=i,
                      fixed_path=joint.get("fixed_path", []))
        if rotation["status"] == "FAIL":
            reason = rotation["reason"]
            if reason in ("INITIAL_INTERFERENCE", "ROTATION_BLOCKED"):
                pair = _pair(rotation["parts"], n)
                angle = rotation["first_blocked_deg"]
                if (type(angle) not in (float, int) or not isfinite(angle) or not 0 <= angle <= 360
                        or (angle == 0) != (reason == "INITIAL_INTERFERENCE")):
                    raise ValueError("转动类型与首个干涉角不一致")
                if angle == 0:
                    # 两种容差允许不同，0° 干涉不一定有静态超限证据。
                    f = contacts.setdefault(pair, dict(code=reason, sources=[]))
                    f["sources"].append(path + ".rotation")
                else:
                    issue(reason, path + ".rotation", parts=list(pair), joint=i, first_blocked_deg=angle)
            else:
                issue(reason, path + ".rotation", joint=i)
        directions = [s for s in ("negative", "positive") if s in axial]
        for side in directions:
            d = axial[side]
            wait(path + ".axial." + side, d)
            if d["status"] == "FAIL":
                issue(d["reason"], path + ".axial." + side, joint=i, direction=side,
                      support=d.get("support"), loss_at_ldu=d.get("loss_at_ldu"))
        if (axial["status"] == "FAIL" and not directions
                and not (axial.get("reason") == "CLIP_NOT_SEATED"
                         and checks.get("clip_fit", {}).get("status") == "FAIL")):
            issue(axial.get("reason", "AXIAL"), path + ".axial", joint=i)

    for pair, f in sorted(contacts.items()):
        f.update(parts=list(pair), tyres=[i for i in pair if i in tyres],
                 guards=[i for i in pair if roles[i].startswith("car mudguard ")])
        findings.append(f)
    mech = checks["mechanism"]
    if ((mechanical_failure and mech["status"] != "FAIL")
            or (mechanical_pending and mech["status"] == "PASS")):
        raise ValueError("机械总状态遗漏了目标关节或装配检查的结果")
    if mech["status"] == "FAIL" and not mechanical_failure:
        issue(mech.get("reason", "MECHANISM"), "checks.mechanism")
    if not mechanical_pending:
        wait("checks.mechanism", mech)
    if status == "FAIL":
        unique = {(level, reason, tuple(sorted(ids))) for level, reason, ids in targets(report)}
        scopes.extend(dict(level=l, reason=r, parts=list(ids)) for l, r, ids in sorted(unique))
    return result
