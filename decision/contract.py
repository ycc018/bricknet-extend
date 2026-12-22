"""验证器原生 v0.1 与旧决策任务 v0.2。仅完整综合报告可产生 ELIGIBLE。"""

import json
from copy import deepcopy
from pathlib import Path

STATES = ("PASS", "FAIL", "UNKNOWN", "SKIPPED")
IDENTITY = ("schema_version", "candidate_id", "version", "request_id")


def require(ok, name):
    if not ok:
        raise ValueError(name)


def _string(x):
    return isinstance(x, str) and bool(x.strip())


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        require(k not in obj, "重复 JSON 键 " + k)
        obj[k] = v
    return obj


def loads(text):
    value = json.loads(text, object_pairs_hook=_unique)
    json.dumps(value, allow_nan=False)
    return value


def read(path):
    return loads(Path(path).read_text(encoding="utf-8-sig"))


TASK = read(Path(__file__).with_name("car_task.json"))
REQUIRED = tuple(TASK["required"])
PREFERRED = tuple(TASK["preferred"])
FULL_SCOPES = ("v0.1", "v0.2")


def _identity(obj):
    require(isinstance(obj, dict) and obj.get("schema_version") in ("0.1", "0.2"), "schema_version")
    require(_string(obj.get("request_id")) and _string(obj.get("candidate_id")), "请求或候选编号")
    require(type(obj.get("version")) is int and obj["version"] > 0, "版本号")


def validate_preferences(preferred):
    require(isinstance(preferred, dict) and preferred.keys() <= set(PREFERRED), "外观偏好")
    if "body_color" in preferred:
        color = preferred["body_color"]
        require(isinstance(color, dict) and color.keys() == {"value"} and _string(color["value"]), "车身颜色")
    if "appearance" in preferred:
        params = preferred["appearance"]
        require(isinstance(params, dict) and params.keys() <= {"description", "min_score"}, "外观参数")
        require("description" not in params or _string(params["description"]), "外观描述")
        if "min_score" in params:
            v = params["min_score"]
            require(type(v) in (float, int) and 0 < v <= 1, "图文阈值")


def validate_request(q):
    _identity(q)
    require(_string(q.get("model_path")) and q["model_path"].lower().endswith(".ldr"), "model_path")
    if q["schema_version"] == "0.1":
        require(not Path(q["model_path"]).anchor, "需使用相对路径")
        required = q.get("required")
        require(isinstance(required, dict) and set(required) == set(REQUIRED), "须包含固定的 13 项必检")
        normalized = dict(required)
        if normalized["straight_roll"] == {}:
            normalized["straight_roll"] = {"surface": "level"}
        require(
            json.dumps(normalized, sort_keys=True) == json.dumps(TASK["required"], sort_keys=True),
            "四轮小车必检参数不匹配",
        )
        validate_preferences(q.get("preferred", {}))
        return
    for key, values in TASK.items():
        require(
            json.dumps(q.get(key), sort_keys=True) == json.dumps(values, sort_keys=True),
            "四轮小车固定任务不匹配 " + key,
        )


def request(cid, version, rid, model_path, prompt, *, preferences=None):
    q = dict(
        schema_version="0.2",
        candidate_id=cid,
        version=version,
        request_id=rid,
        model_path=model_path,
        prompt=prompt,
        **deepcopy(TASK),
    )
    if preferences is not None:
        q.update(schema_version="0.1", model_path="../" + model_path, preferred=deepcopy(preferences))
        q["required"]["straight_roll"] = {}
    validate_request(q)
    return q


def _evidence(item):
    require(isinstance(item, dict), "证据必须是对象")
    ids = item.get("part_ids", [])
    require(isinstance(ids, list) and all(type(i) is int and i >= 0 for i in ids), "part_ids")
    require(len(set(ids)) == len(ids), "重复的零件实例")
    if "depends_on" in item:
        deps = item["depends_on"]
        require(
            deps in REQUIRED
            if isinstance(deps, str)
            else isinstance(deps, list) and bool(deps) and all(v in REQUIRED for v in deps),
            "前置检查编号无效",
        )
    if "code" in item:
        require(_string(item["code"]), "原因码无效")
    if "status" in item:
        require(item["status"] in STATES, "明细状态")
    for key in ("first_blocked_deg", "last_clear_deg", "penetration_ldu", "depth_ldu"):
        if key not in item or (key == "last_clear_deg" and item[key] is None):
            continue
        v = item[key]
        require(
            type(v) in (float, int) and 0 <= v < float("inf") and (not key.endswith("_deg") or v <= 360), key
        )
    if "first_blocked_deg" in item and item.get("last_clear_deg") is not None:
        require(item["last_clear_deg"] < item["first_blocked_deg"], "转动区间")


def _classification(states):
    failed = [k for k in REQUIRED if states.get(k) == "FAIL"]
    pending = [k for k in REQUIRED if states.get(k) not in ("FAIL", "PASS")]
    return {
        "outcome": "FAILED" if failed else "INCOMPLETE" if pending else "ELIGIBLE",
        "failed": failed,
        "pending": pending,
    }


def _results(q, r):
    """验证原始身份和覆盖范围。unsupported 项只在内部视图中转为未知。"""
    validate_request(q)
    _identity(r)
    require(all(r[k] == q[k] for k in IDENTITY), "报告与当前请求不匹配")
    require(isinstance(r.get("results"), list), "缺少 results")
    rows = list(r["results"])
    if q["schema_version"] == "0.1":
        unsupported = r.get("unsupported")
        require(isinstance(unsupported, list) and all(_string(k) for k in unsupported), "unsupported")
        for k in unsupported:
            rows.append(
                dict(check=k, status="UNKNOWN", code="UNSUPPORTED", reason="验证器未支持该项。", evidence=[])
            )
    else:
        require("unsupported" not in r, "v0.2 不接受 unsupported")
    states = {}
    for row in rows:
        require(isinstance(row, dict), "检查记录")
        k, status = row.get("check"), row.get("status")
        require(_string(k) and k not in states and status in STATES, "检查重复或状态无效")
        require(_string(row.get("code")) and _string(row.get("reason")), "缺少原因")
        ev = row.get("evidence")
        require(isinstance(ev, list), "缺少 evidence 数组")
        for item in ev:
            _evidence(item)
            if k == "sweep" and "first_blocked_deg" in item:
                require(status == "FAIL" and item.get("status", status) == "FAIL", "受阻角与转动状态不一致")
                angle = item["first_blocked_deg"]
                code = item.get("code", row["code"])
                require(
                    not (
                        code == "INITIAL_INTERFERENCE"
                        and angle > 0
                        or code in ("ROTATION_BLOCKED", "ROTATION_COLLISION")
                        and angle == 0
                    ),
                    "受阻角与原因不一致",
                )
        details = [item["status"] for item in ev if "status" in item]
        require("FAIL" not in details or status == "FAIL", "明细失败被隐藏")
        if status in ("PASS", "SKIPPED"):
            require(all(s == status for s in details), "明细与汇总冲突")
        states[k] = status
    require(set(states) == set(REQUIRED) | q.get("preferred", {}).keys(), "缺少检查或存在未请求的检查")
    return _classification(states), rows


def assess(q, r):
    return _results(q, r)[0]


CATEGORIES = {
    "parse": "A1",
    "connectivity": "A2",
    "duplicate": "A3",
    "static_collision": "A4",
    "wheel_count": "B1",
    "alignment": "B2",
    "mount": "B3",
    "rotation": "C1",
    "sweep": "C3",
    "retention": "C4",
    "stability": "D1",
    "ground_contact": "D2",
    "straight_roll": "D4",
}
CODES = {
    "AXIS_LOCKED": "C2",
    "FIXED_PATH_LOCK": "C2",
    "CLIP_NOT_SEATED": "B4",
    "CROSS_MISALIGNED": "B3",
    "AXIS_MISALIGNED": "B2",
    "BODY_GROUNDED": "D3",
    "CHASSIS_CONTACT": "D3",
    "CHASSIS_GROUNDED": "D3",
    "LOW_CLEARANCE": "D3",
    "ROLL_CHASSIS_CONTACT": "D3",
    "YAW_EXCEEDED": "D5",
    "LATERAL_DRIFT": "D5",
    "YAW_DRIFT": "D5",
    "DEVIATION": "D5",
    "INITIAL_INTERFERENCE": "A4",
}


def uncertainty(status, code):
    if status == "SKIPPED":
        return "U4"
    if code in ("UNSUPPORTED_PART", "UNSUPPORTED_RECORD", "MIRRORED_GEOMETRY", "MISSING_MESH"):
        return "U1"
    if code in (
        "CROSS_SHALLOW",
        "SHALLOW_INSERTION",
        "JOINT_UNRESOLVED",
        "MOUNT_UNRESOLVED",
        "PARTIAL_BEARING_FIT",
        "COUPLED_JOINTS",
        "UNRESOLVED_CONNECTION",
        "UNASSIGNED_WHEELS",
        "INTEGRATED_WHEEL",
        "NO_IDENTIFIED_PIVOT",
    ):
        return "U2"
    if code in (
        "CLIP_RETENTION_UNVERIFIED",
        "PIN_RETENTION_UNVERIFIED",
        "JOURNAL_RETENTION_UNVERIFIED",
        "UNSUPPORTED_RETENTION",
        "STOP_AT_SUPPORT_LIMIT",
        "EXCESSIVE_AXIAL_PLAY",
        "AXIAL_PLAY_AT_LIMIT",
    ):
        return "U3"
    return "UNKNOWN"


def report_diagnosis(q, r, *, count=None):
    """保留原报告的来源。相同无序对的静态和零度证据只计一次。"""
    classification, rows = _results(q, r)
    pairs, findings, uncertainties = {}, [], []
    for row in rows:
        k = row["check"]
        for e in row["evidence"]:
            require(count is None or all(i < count for i in e.get("part_ids", [])), "证据实例编号越界")
        if k in classification["pending"]:
            dependencies = set()
            for e in row["evidence"]:
                deps = e.get("depends_on", [])
                dependencies.update([deps] if isinstance(deps, str) else deps)
            uncertainties.append(
                {
                    "check": k,
                    "status": row["status"],
                    "code": row["code"],
                    "reason": row["reason"],
                    "category": uncertainty(row["status"], row["code"]),
                    "depends_on": sorted(dependencies),
                }
            )
        if k not in classification["failed"]:
            continue
        # Whole-vehicle tests can fail even when every individual wheel passed.
        # A summary-only fault must not inherit a passing wheel's part IDs.
        failures = [(i, e) for i, e in enumerate(row["evidence"]) if e.get("status", "FAIL") == "FAIL"]
        for i, e in failures or [(None, {})]:
            ids = sorted(e.get("part_ids", []))
            code = e.get("code", row["code"])
            require(_string(code), "无效原因码")
            category = CODES.get(code, CATEGORIES[k])
            if k == "sweep":
                angle = e.get("first_blocked_deg")
                if angle is not None:
                    category = "A4" if angle == 0 else "C3"
                elif code != "INITIAL_INTERFERENCE":
                    category = "SWEEP_UNLOCATED"
            source = {
                "check": k,
                "index": i,
                "code": code,
                "evidence": deepcopy(e),
            }
            finding = {"category": category, "parts": ids, "sources": [source]}
            if category in ("A3", "A4") and len(ids) == 2:
                require(ids[0] != ids[1], "无效碰撞对")
                key = tuple(ids)
                if key in pairs:
                    pairs[key]["sources"].append(source)
                    if category == "A3":
                        pairs[key]["category"] = "A3"
                else:
                    pairs[key] = finding
            else:
                findings.append(finding)
    findings.extend(pairs[key] for key in sorted(pairs))
    return {
        "classification": classification,
        "findings": findings,
        "uncertainties": uncertainties,
        "preferences": {x["check"]: x["status"] for x in rows if x["check"] in PREFERRED},
    }


def _combined(states):
    if "FAIL" in states:
        return "FAIL"
    if not states or all(s == "SKIPPED" for s in states):
        return "SKIPPED"
    return "PASS" if all(s == "PASS" for s in states) else "UNKNOWN"


def stage_summary(native):
    """内部视图，不补造缺失的整车结果，也不冒充 v0.2 报告。"""
    checks = native["checks"]
    states = {
        ("duplicate" if k == "duplicates" else k): row["status"]
        for k, row in checks.items()
        if k in ("parse", "connectivity", "duplicates", "static_collision", "wheel_count")
    }
    require(all(s in STATES for s in states.values()), "阶段一状态无效")
    if states.get("wheel_count") and checks["wheel_count"].get("expected") != 4:
        states.pop("wheel_count")
    joints = [j for j in native.get("joints", []) if j["target"]]
    mech = checks.get("mechanism", {})
    if states.get("parse") == "PASS":
        rotation, alignment = [], []
        for j in joints:
            s, reason = j["constraint_status"], j.get("reason")
            rotation.append(s if s != "FAIL" or reason == "AXIS_LOCKED" else "SKIPPED")
            alignment.append(s if s != "FAIL" or reason == "AXIS_MISALIGNED" else "SKIPPED")
        if mech.get("reason") == "NO_IDENTIFIED_PIVOT":
            rotation.append(mech["status"])
        if mech.get("unassigned_wheels"):
            rotation.append("UNKNOWN")
            alignment.append("UNKNOWN")
        states["rotation"] = _combined(rotation)
        states["alignment"] = _combined(alignment)
        states["mount"] = _combined(
            [checks[k]["status"] for k in ("fixed_fit", "clip_fit", "bearing_fit") if k in checks]
        )
        states["sweep"] = _combined([j["rotation"]["status"] for j in joints])
        states["retention"] = _combined([j["axial"]["status"] for j in joints])
    result = _classification(states)
    require(native["status"] != "FAIL" or result["failed"], "阶段一失败未被归类")
    return dict(
        **result,
        states=states,
        missing=[k for k in REQUIRED if k not in states],
        scope="stage_one",
        native_status=native["status"],
    )
