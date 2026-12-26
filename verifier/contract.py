"""将结构、机构、仿真与外观证据整理成 BrickNet v0.1 的单次请求报告。"""

import json
from pathlib import Path

from . import DEFAULT_CONFIG, verify
from .constraints import misaligned


BASIC = {"parse", "connectivity", "duplicate", "static_collision", "wheel_count"}
MECHANICAL = {"alignment", "mount", "rotation", "retention", "sweep"}
GRAVITY = {"stability", "ground_contact", "straight_roll"}
VISUAL = {"body_color", "appearance"}


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("请求 JSON 存在重复字段")
    return obj


def read_request(path):
    q = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(q, dict) or q.get("schema_version") != "0.1":
        raise ValueError("schema_version 必须是字符串 0.1")
    for key in ("request_id", "candidate_id", "model_path"):
        if not isinstance(q.get(key), str) or not q[key].strip():
            raise ValueError(f"{key} 必须为非空字符串")
    if type(q.get("version")) is not int or q["version"] < 1:
        raise ValueError("version 必须是正整数")
    if "prompt" in q and not isinstance(q["prompt"], str):
        raise ValueError("prompt 必须是字符串")
    model = Path(q["model_path"])
    if model.anchor or model.suffix.lower() != ".ldr":
        raise ValueError("model_path 必须是相对请求文件的 .ldr 路径")
    required, preferred = q.get("required"), q.get("preferred", {})
    if not isinstance(required, dict) or not required or not isinstance(preferred, dict):
        raise ValueError("required 必须为非空对象，preferred 必须为对象")
    if required.keys() & preferred.keys():
        raise ValueError("required 与 preferred 不能包含相同的检查项")
    checks = required | preferred
    if any(not k.strip() or not isinstance(v, dict) for k, v in checks.items()):
        raise ValueError("检查编号不能为空，参数必须为对象")
    if "wheel_count" in checks:
        expected = checks["wheel_count"].get("expected")
        if type(expected) is not int or expected < 0:
            raise ValueError("wheel_count.expected 必须是非负整数")
    if "sweep" in checks:
        target, angle = checks["sweep"].get("target"), checks["sweep"].get("range_deg")
        if not isinstance(target, str) or not target.strip():
            raise ValueError("sweep.target 必须明确指定旋转目标")
        if type(angle) not in (int, float) or not 0 < angle <= 360:
            raise ValueError("sweep.range_deg 必须大于 0 且不超过 360")
    if "body_color" in checks:
        color = checks["body_color"].get("value")
        if checks["body_color"].keys() != {"value"} or not isinstance(color, str) or not color.strip():
            raise ValueError("body_color.value 必须为非空颜色名称")
    if "appearance" in checks:
        params = checks["appearance"]
        if params.keys() - {"description", "min_score"}:
            raise ValueError("appearance 只接受 description 和 min_score")
        if "description" in params and (not isinstance(params["description"], str) or not params["description"].strip()):
            raise ValueError("appearance.description 必须为非空字符串")
        if "min_score" in params and (type(params["min_score"]) not in (int, float)
                                      or not 0 < params["min_score"] <= 1):
            raise ValueError("appearance.min_score 必须大于 0 且不超过 1")
    return q


def basic_result(name, checks):
    item = checks["duplicates" if name == "duplicate" else name]
    status = item["status"]
    if name == "parse":
        if status == "PASS":
            return status, "OK", "装配记录和位姿可读。", [dict(part_count=item["parts"])]
        code = item["reason"]
        reason = {
            "EMPTY_MODEL": "模型没有零件记录。",
            "INVALID_PART_RECORD": "零件记录字段数量不正确。",
            "INVALID_NUMBER": "颜色或位姿中存在无效数字。",
            "INVALID_POSE": "零件的坐标或旋转矩阵无效。",
            "UNSUPPORTED_PART": "零件目录无法识别该型号。",
            "UNSUPPORTED_RECORD": "存在当前平铺装配解析器不支持的记录。",
            "MIRRORED_GEOMETRY": "当前版本无法确认镜像零件的几何关系。",
        }[code]
        detail = {k: item[k] for k in ("line", "model", "detail") if k in item}
        return status, code, reason, [detail] if detail else []
    if name == "connectivity":
        groups = item["components"]
        evidence = [dict(component_count=len(groups))]
        if status == "FAIL":
            # Graph components are tuples. Match the JSON array contract in memory too.
            evidence.extend(dict(part_ids=list(group)) for group in groups)
            return status, "DISCONNECTED", f"装配分为 {len(groups)} 个独立组件。", evidence
        return status, "OK", "全部零件位于同一连通组件。", evidence
    if name == "duplicate":
        pairs = [dict(part_ids=pair) for pair in item["pairs"]]
        if pairs:
            return status, "DUPLICATE_PLACEMENT", f"发现 {len(pairs)} 对同型号同位姿零件。", pairs
        return status, "OK", "未发现重复放置的零件。", []
    if name == "static_collision":
        hits = item["collisions"]
        evidence = []
        for h in hits + item["fit_overlaps"]:
            detail = dict(part_ids=h["parts"], models=h["models"], penetration_ldu=h["depth_ldu"],
                          category=h["category"], tolerance_ldu=h["tolerance_ldu"], same_body=h["same_body"],
                          connection_kinds=h["connection_kinds"], duplicate=h["duplicate"])
            if "excess_ldu" in h:
                detail.update(status="FAIL", code="STATIC_COLLISION", excess_ldu=h["excess_ldu"])
            else:
                detail.update(status="PASS", code="WITHIN_FIT_TOLERANCE")
            evidence.append(detail)
        if item["missing_meshes"]:
            evidence.append(dict(part_ids=item["missing_meshes"], status="UNKNOWN", code="MISSING_MESH"))
        if hits:
            return status, "STATIC_COLLISION", f"初始姿态下有 {len(hits)} 对零件穿透超限。", evidence
        if item["missing_meshes"]:
            return status, "MISSING_MESH", "部分碰撞网格缺失，无法排除穿插。", evidence
        return status, "OK", "初始姿态未发现超容差穿插。", evidence
    # 只有仍含未识别的内置轮位时，已识别数量才不能作为总数。
    detail = dict(expected=item["expected"], part_ids=item["detected"])
    if item["paired"]:
        detail["two_position_part_ids"] = item["paired"]
    if item["unresolved"]:
        detail.update(unresolved_part_ids=item["unresolved"], identified_count=item["identified_count"])
    else:
        detail["observed"] = item["identified_count"]
    if status == "UNKNOWN":
        return status, "WHEEL_COUNT_UNRESOLVED", "组合件的内置轮位数量无法确定。", [detail]
    if status == "FAIL":
        return status, "WHEEL_COUNT_MISMATCH", "已识别的轮位数量与要求冲突。", [detail]
    return status, "OK", "识别出的轮位数量符合要求。", [detail]


PASS_REASON = {
    "alignment": "已检查的转轴、支撑和轮毂在同轴容差内。",
    "mount": "已识别的十字配合、轮孔或卡扣套入量符合几何要求。",
    "rotation": "未发现通过固定连接锁死目标轴的路径。",
    "retention": "目标轴双向均有限位，轴向游隙在复核阈值内。",
    "sweep": "目标轴整圈采样未发现超容差干涉，仅代表采样净空。",
}
REASON = {
    "JOINT_UNRESOLVED": "无法可靠确定请求的转轴或轮组。",
    "MOUNT_UNRESOLVED": "未找到可核验的十字配合、轮孔或轮销卡扣。",
    "PARTIAL_COVERAGE": "部分目标已检查，其余目标因前置条件不足而跳过。",
    "MOUNT_UNCERTAIN": "配合关系未确认，依赖该安装的检查已跳过。",
    "FIXED_PATH_LOCK": "固定连接形成锁死路径，目标轴无法独立转动。",
    "AXIS_MISALIGNED": "转轴与支撑的角度或横向偏移超限。",
    "CROSS_MISALIGNED": "十字孔与轴的角度、偏移或扭转误差超限。",
    "SHALLOW_INSERTION": "十字轴插入过浅，固定关系需要复核。",
    "PARTIAL_BEARING_FIT": "轮孔与轴的有效段仅部分重叠，需要复核。",
    "CLIP_NOT_SEATED": "卡扣超出轮销有效段，未正确就位。",
    "CLIP_RETENTION_UNVERIFIED": "卡扣的几何阻挡不能证明实际保持力。",
    "PIN_RETENTION_UNVERIFIED": "已测量销在孔内的双向位移，弹性防脱能力仍需复核。",
    "JOURNAL_RETENTION_UNVERIFIED": "已测量轮毂圆柱轴与轴套的双向位移，实际防脱能力仍需复核。",
    "UNSUPPORTED_RETENTION": "该关节不能用直轴限位确认保持能力。",
    "SUPPORT_LOST": "至少一个方向在限位前失去支撑。",
    "STOP_AT_SUPPORT_LIMIT": "限位与失去支撑的位置过近，无法确定先后。",
    "AXIAL_PLAY_AT_LIMIT": "轴向游隙区间跨过复核阈值。",
    "EXCESSIVE_AXIAL_PLAY": "轴向游隙超过复核阈值，需确认保持能力。",
    "INITIAL_INTERFERENCE": "初始姿态已经发生运动组与其他零件的超限干涉。",
    "ROTATION_COLLISION": "旋转途中发生干涉，首次超限采样角不代表精确接触角。",
    "MISSING_MESH": "部分碰撞网格缺失，无法完成几何判断。",
    "COUPLED_JOINTS": "多个关节耦合，无法确定独立运动组。",
}


def mechanical_result(name, evidence):
    if not evidence:
        code = "MOUNT_UNRESOLVED" if name == "mount" else "JOINT_UNRESOLVED"
        return "UNKNOWN", code, REASON[code], []
    states = {e["status"] for e in evidence}
    if states == {"PASS"}:
        return "PASS", "OK", PASS_REASON[name], evidence
    if "FAIL" not in states and "SKIPPED" in states and len(states) > 1:
        return "UNKNOWN", "PARTIAL_COVERAGE", REASON["PARTIAL_COVERAGE"], evidence
    status = "FAIL" if "FAIL" in states else "UNKNOWN" if "UNKNOWN" in states else "SKIPPED"
    code = next(e["code"] for e in evidence if e["status"] == status)
    reason = REASON[code]
    if status == "SKIPPED" and code != "MOUNT_UNCERTAIN":
        reason = "前置条件未满足，已跳过本项。" + reason
    return status, code, reason, evidence


def mounts(raw, require_wheels):
    connections = raw["connections"]
    wheels = raw["checks"].get("wheel_count", {})
    unresolved = set(wheels.get("detected", [])) | set(wheels.get("unresolved", []))
    shafts, targets = {}, {}
    for n, joint in enumerate(raw["joints"]):
        for idx in joint["edges"]:
            pivot = connections[idx]
            targets[idx] = f"axis_{n}"
            if pivot["subtypes"][1] in ("axle", "pin"):
                shafts.setdefault(pivot["parts"][1], set()).add(f"axis_{n}")
        for idx in joint.get("clip_edges", []):
            targets[idx] = f"axis_{n}"
    for idx, edge in enumerate(connections):
        a, b = edge["parts"]
        if "engagement_ldu" in edge:
            status = {"fixed": "PASS", "invalid": "FAIL", "unknown": "UNKNOWN"}[edge["kind"]]
            code = "SHALLOW_INSERTION" if status == "UNKNOWN" else edge.get("reason", "OK")
            detail = dict(status=status, code=code, insertion_ldu=edge["engagement_ldu"],
                          insertion_ratio=edge["engagement_ratio"], required_insertion_ldu=edge["required_engagement_ldu"],
                          twist_error_deg=edge["twist_error_deg"], angle_error_deg=edge["angle_error_deg"],
                          offset_ldu=edge["offset_ldu"])
            # 同一根轴上可以有多个独立转动的轮，不能把配合任意归到最后一个关节。
            ids = shafts.get(b, set())
            target = next(iter(ids)) if len(ids) == 1 else None
        elif "clip_fit" in edge:
            fit = edge["clip_fit"]
            detail = dict(status=fit["status"], code=fit.get("reason", "OK"),
                          insertion_ldu=fit["overlap_ldu"], clip_length_ldu=fit["clip_length_ldu"],
                          inner_margin_ldu=fit["inner_margin_ldu"], outer_margin_ldu=fit["outer_margin_ldu"],
                          overhang_ldu=fit["overhang_ldu"])
            target = targets.get(idx)
        elif "bearing_fit" in edge:
            detail = edge["bearing_fit"].copy()
            target = targets[idx]
        else:
            continue
        unresolved.discard(b if edge["subtypes"][1] == "bar" and "bearing_fit" in edge else a)
        if target is not None:
            detail["target_id"] = target
        yield dict(part_ids=[a, b], **detail)
    if unresolved:
        yield dict(part_ids=sorted(unresolved), status="UNKNOWN", code="MOUNT_UNRESOLVED")
    elif require_wheels and not wheels.get("detected"):
        yield dict(part_ids=[], status="UNKNOWN", code="MOUNT_UNRESOLVED", cause="NO_WHEEL_TARGET")


def axis_detail(name, joint, config):
    reason = joint.get("reason")
    if name == "rotation" and reason == "AXIS_LOCKED":
        return dict(status="FAIL", code="FIXED_PATH_LOCK", locked_path=joint["fixed_path"])
    if name == "alignment" and "angle_error_deg" in joint:
        angle, offset = joint["angle_error_deg"], joint["offset_ldu"]
        bad = misaligned(angle, offset, config)
        return dict(status="FAIL" if bad else "PASS", code="AXIS_MISALIGNED" if bad else "OK",
                    angle_error_deg=angle, offset_ldu=offset)
    if reason == "COUPLED_JOINTS" and name in ("rotation", "alignment"):
        return dict(status="UNKNOWN", code=reason)
    if joint["rotation"]["status"] == "SKIPPED":
        code, dependency = {
            "AXIS_LOCKED": ("FIXED_PATH_LOCK", "rotation"),
            "CROSS_SHALLOW": ("MOUNT_UNCERTAIN", "mount"),
            "CROSS_MISALIGNED": ("CROSS_MISALIGNED", "mount"),
            "AXIS_MISALIGNED": ("AXIS_MISALIGNED", "alignment"),
            "COUPLED_JOINTS": ("COUPLED_JOINTS", "rotation"),
        }[reason]
        return dict(status="SKIPPED", code=code, depends_on=dependency)
    if name == "rotation":
        if joint["constraint_status"] == "UNKNOWN":
            return dict(status="UNKNOWN", code="JOINT_UNRESOLVED")
        return dict(status="PASS", code="OK")
    if name == "sweep":
        scan = joint["rotation"]
        code = scan.get("reason", "OK")
        if code == "ROTATION_BLOCKED":
            code = "ROTATION_COLLISION"
        detail = dict(status=scan["status"], code=code)
        if scan["status"] == "PASS" and joint["constraint_status"] == "UNKNOWN":
            detail.update(status="UNKNOWN", code="JOINT_UNRESOLVED")
        for key, dest in (("parts", "part_ids"), ("depth_ldu", "penetration_ldu"),
                          ("scanned_deg", "sampled_range_deg"), ("max_depth_ldu", "max_penetration_ldu"),
                          ("last_clear_deg", "last_clear_deg"), ("first_blocked_deg", "first_blocked_deg"),
                          ("samples", "samples"), ("missing_meshes", "missing_meshes")):
            if scan.get(key) is not None:
                detail[dest] = scan[key]
        return detail

    axial = joint["axial"]
    status = axial["status"]
    detail = dict(status=status)
    if status == "SKIPPED":
        detail["depends_on"] = "sweep"
    for key in ("axial_play_ldu", "play_interval_ldu"):
        if key in axial:
            detail[key] = axial[key]
    if "parts" in axial:
        detail["part_ids"] = axial["parts"]
    for side in ("negative", "positive"):
        if side not in axial:
            continue
        point = axial[side].copy()
        if "parts" in point:
            point["part_ids"] = point.pop("parts")
            point["penetration_ldu"] = point.pop("depth_ldu")
        if "reason" in point:
            point["code"] = point.pop("reason")
            if point["status"] == status and "reason" not in axial:
                detail["code"] = point["code"]
        detail[side] = point
    if "code" not in detail:
        detail["code"] = "OK" if status == "PASS" else axial["reason"]
    return detail


def axes(name, raw, target):
    if target not in ("independent_axes", "wheel_groups"):
        return
    for n, joint in enumerate(raw["joints"]):
        if target == "wheel_groups" and not joint["wheels"]:
            continue
        parts = {p for idx in joint["edges"] for p in raw["connections"][idx]["parts"]}
        detail = axis_detail(name, joint, raw["config"])
        detail["target_id"] = f"axis_{n}"
        detail.setdefault("part_ids", sorted(parts.union(joint["wheels"])))
        if joint["wheels"]:
            detail["wheel_ids"] = joint["wheels"]
            detail.update(module=joint["module"], shaft_ids=joint["shafts"],
                          support_ids=joint["supports"], tyre_ids=joint["tyres"])
        if name == "retention" and "clip_edges" in joint:
            pulls = []
            for idx in joint["clip_edges"]:
                edge = raw["connections"][idx]
                if "pull" in edge.get("clip_fit", {}):
                    pulls.append(dict(part_ids=edge["parts"], **edge["clip_fit"]["pull"]))
            if pulls:
                detail["pull"] = pulls
        yield detail
    checks = raw["checks"]
    unresolved = set(checks["mechanism"].get("unassigned_wheels", []))
    if name == "retention":
        for idx in checks.get("clip_fit", {}).get("invalid_edges", []):
            edge = raw["connections"][idx]
            if edge["parts"][0] in unresolved:
                yield dict(status="FAIL", code="CLIP_NOT_SEATED", part_ids=edge["parts"],
                           overhang_ldu=edge["clip_fit"]["overhang_ldu"])
                unresolved.remove(edge["parts"][0])
    integrated = checks["mechanism"].get("integrated_wheels", [])
    for cause, ids in (("INTEGRATED_WHEELS", integrated), ("UNASSIGNED_WHEELS", sorted(unresolved))):
        if ids:
            yield dict(status="UNKNOWN", code="JOINT_UNRESOLVED", cause=cause, part_ids=ids,
                       models=[raw["parts"][i] for i in ids])
    if target == "wheel_groups" and not integrated and not checks.get("wheel_count", {}).get("detected"):
        yield dict(status="UNKNOWN", code="JOINT_UNRESOLVED", cause="NO_WHEEL_TARGET", part_ids=[])


def verify_request(path, *, config=DEFAULT_CONFIG, views_dir=None):
    """解析请求路径，执行原验证器，仅返回所请求检查项的 v0.1 报告。"""
    path = Path(path)
    q = read_request(path)
    scope = q["required"] | q.get("preferred", {})
    visual = {key: params for key, params in scope.items() if key in VISUAL}
    if "appearance" in visual and "prompt" in q:
        visual["appearance"] = {"description": q["prompt"]} | visual["appearance"]
    text = (path.parent / q["model_path"]).read_text(encoding="utf-8-sig")
    raw = verify(text, required_wheels=scope.get("wheel_count", {}).get("expected"), config=config,
                 gravity=bool(GRAVITY & scope.keys()), roll="straight_roll" in scope,
                 visual=visual, views_dir=views_dir)
    checks = raw["checks"]
    # 必需的车轮缺失时，附属关节不能替代轮组。仅偏好轮数时不改变必检范围。
    require_wheels = q["required"].get("wheel_count", {}).get("expected", 0) > 0
    wheels = checks.get("wheel_count", {})
    wheel_scope = require_wheels or wheels.get("detected") or wheels.get("unresolved")
    report = {k: q[k] for k in ("schema_version", "request_id", "candidate_id", "version")}
    report.update(results=[], unsupported=[])
    for name, params in scope.items():
        if name not in BASIC | MECHANICAL | GRAVITY | VISUAL or (name == "sweep" and params["range_deg"] != 360):
            report["unsupported"].append(name)
            continue
        if name != "parse" and checks["parse"]["status"] != "PASS":
            status, code, reason = "SKIPPED", "PARSE_REQUIRED", "装配未能完整解析，已跳过依赖模型的检查。"
            evidence = [dict(depends_on="parse", code=checks["parse"]["reason"])]
        elif name in BASIC:
            status, code, reason, evidence = basic_result(name, checks)
        elif name in GRAVITY | VISUAL:
            report["results"].append(dict(check=name, **checks[name]))
            continue
        else:
            if name == "mount":
                details = mounts(raw, require_wheels)
            else:
                target = "wheel_groups" if wheel_scope else "independent_axes"
                details = axes(name, raw, params["target"] if name == "sweep" else target)
            status, code, reason, evidence = mechanical_result(name, list(details))
        report["results"].append(dict(check=name, status=status, code=code, reason=reason, evidence=evidence))
    return report
