"""复测 v0.1 对照、刚体变换和数值步长。只修改临时副本。"""

import json
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import yaml

from experiments.phase1.cases import cases
from experiments.phase1.generated import REQUIRED
from experiments.phase1.run import table
from verifier import DEFAULT_CONFIG, gravity, summarize, verify
from verifier.contract import verify_request
from verifier.topology import DEPTH_EPS_LDU
from .audit import OUT


def request(folder, text, name, required, config=DEFAULT_CONFIG):
    q = dict(schema_version="0.1", request_id=uuid4().hex, candidate_id=name, version=1,
             model_path="model.ldr", required=required)
    (folder / "model.ldr").write_text(text, encoding="utf-8")
    path = folder / "request.json"
    path.write_text(json.dumps(q), encoding="utf-8")
    result = verify_request(path, config=config)
    checks = {row["check"]: row for row in result["results"]}
    assert not result["unsupported"] and checks.keys() == required.keys()
    return checks


def controls(folder):
    for split in ("dev", "test"):
        for case in cases(split):
            required = REQUIRED.copy()
            if case["wheels"] is None:
                del required["wheel_count"]
                required["sweep"] = dict(target="independent_axes", range_deg=360)
            else:
                required["wheel_count"] = dict(expected=case["wheels"])
            checks = request(folder, case["ldr"], case["id"], required)
            yield dict(split=split, id=case["id"], expected=case["expected"],
                       predicted=summarize({e["status"] for e in checks.values()}),
                       codes="|".join(e["code"] for e in checks.values() if e["status"] != "PASS"))


def yaw90(lines):
    rot = np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]])
    for line in lines:
        f = line.split()
        pose = np.array(f[2:14], float)
        xyz = rot @ pose[:3] + [60, 8, -40]
        orientation = rot @ pose[3:].reshape(3, 3)
        yield " ".join([*f[:2], *map(str, xyz), *map(str, orientation.flat), f[14]])


def collisions(checks, reverse_count=0):
    pairs = set()
    for hit in checks["static_collision"]["evidence"]:
        if hit["status"] == "FAIL":
            i, j = hit["part_ids"]
            if reverse_count:
                i, j = reverse_count - 1 - j, reverse_count - 1 - i
            pairs.add((i, j))
    return pairs


def perturbations(folder, name, text, required, baseline):
    lines = text.splitlines()
    trials = [("reverse", lines[::-1]), ("yaw90", yaw90(lines))]
    if baseline["static_collision"]["status"] == "PASS":
        trials.append(("half_dt", lines))
    for mode, variant in trials:
        dt = gravity.DT / 2 if mode == "half_dt" else gravity.DT
        with patch.object(gravity, "DT", dt):
            checks = request(folder, "\n".join(variant), name, required)
        changed = [k for k in required if any(checks[k][f] != baseline[k][f] for f in ("status", "code"))]
        pairs = collisions(checks, len(lines) if mode == "reverse" else 0)
        yield dict(id=name, mode=mode, changed_checks="|".join(changed),
                   changed_pairs=len(pairs ^ collisions(baseline)),
                   tilt_deg=checks["stability"]["evidence"][0].get("tilt_deg"),
                   distance_ldu=checks["straight_roll"]["evidence"][0].get("distance_ldu"))


def sensitivity(folder, models):
    # 只对可以进入静置检查的样本和原有带胎、裸轮对照改变仿真参数。
    physics = {k: text for k, (text, _, checks) in models.items() if checks["static_collision"]["status"] == "PASS"}
    for stem in ("two-axles", "two-axles-tyres"):
        physics[stem] = Path("tests/models", stem + ".ldr").read_text()
    config = folder / "trial.yaml"
    for key, values in {
        "max_tilt_deg": [3, 5, 10], "ground_tolerance_ldu": [0.05, 0.1, 0.2],
        "min_clearance_ldu": [0.1, 0.5, 1], "max_slip_ratio": [0.02, 0.05, 0.2],
        "min_roll_distance_ldu": [80, 120, 180],
    }.items():
        for value in values:
            config.write_text(yaml.safe_dump({key: value}))
            for name, text in physics.items():
                checks = verify(text, required_wheels=4, roll=True, config=config)["checks"]
                for check in ("stability", "ground_contact", "straight_roll"):
                    yield dict(parameter=key, value=value, id=name, check=check, status=checks[check]["status"])

    cfg = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    for name, (text, q, checks) in models.items():
        if checks["mount"]["code"] == "SHALLOW_INSERTION":
            # 15 和 35 的浅插量均为 17.5 / 40 LDU，比较边界两侧的全部必检项。
            for ratio in (0.35, 0.4375, 0.44, 0.5):
                config.write_text(yaml.safe_dump({"min_cross_engagement_ratio": ratio}))
                trial = request(folder, text, name, q["required"], config)
                for check, result in trial.items():
                    yield dict(parameter="min_cross_engagement_ratio", value=ratio, id=name,
                               check=check, status=result["status"])
        # 基线报告保留了所有超过 0.5 LDU 普通阈值的零件对，可复算更高配合容差。
        for limit in (0.5, 1.0, 1.5):
            hits = [e for e in checks["static_collision"]["evidence"]
                    if e["category"] == "rigid" or e["penetration_ldu"] > limit + DEPTH_EPS_LDU]
            yield dict(parameter="fit_tolerance_ldu", value=limit, id=name, check="static_collision",
                       status="FAIL" if hits else "PASS")
        scores = [v["score"] for v in checks["appearance"]["evidence"][1:]]
        for limit in (0.3, 0.5, 0.7):
            status = "PASS" if min(scores) >= limit else "FAIL" if max(scores) < limit else "UNKNOWN"
            yield dict(parameter="appearance.min_score", value=limit, id=name, check="appearance", status=status)
        if "body_color" in checks:
            for limit in (0.5, 0.6, 0.7):
                result = checks["body_color"]
                if limit != cfg["min_body_color_share"]:
                    config.write_text(yaml.safe_dump({"min_body_color_share": limit}))
                    visual = {"body_color": q["preferred"]["body_color"]}
                    result = verify(text, visual=visual, config=config)["checks"]["body_color"]
                yield dict(parameter="min_body_color_share", value=limit, id=name, check="body_color",
                           status=result["status"])


if __name__ == "__main__":
    models = {}
    for path in sorted((OUT / "reports").glob("*/request.json")):
        q = json.loads(path.read_text(encoding="utf-8"))
        r = json.loads(path.with_name("report.json").read_text(encoding="utf-8"))
        models[path.parent.name] = (path.with_name(q["model_path"]).read_text(), q,
                                    {e["check"]: e for e in r["results"]})
    assert len(models) == 50
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        reference = list(controls(folder))
        table(OUT / "controls.csv", reference)
        print("v0.1", Counter((r["expected"], r["predicted"]) for r in reference), flush=True)
        changes = [row for name, (text, q, checks) in models.items()
                   for row in perturbations(folder, name, text, q["required"], checks)]
        table(OUT / "perturbations.csv", changes)
        print("变换或减半步长后不一致", [r for r in changes if r["changed_checks"] or r["changed_pairs"]], flush=True)
        trials = list(sensitivity(folder, models))
        table(OUT / "sensitivity.csv", trials)
        print("单项记录数", len(trials))
