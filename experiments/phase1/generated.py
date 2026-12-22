"""在同一批 50 个生成装配上运行 v0.1 请求，逐阶段增加检查。"""

import argparse
import csv
import json
from collections import Counter
from itertools import combinations
from pathlib import Path
from shutil import copyfile
from statistics import median
from time import perf_counter
from uuid import uuid4

from verifier import DEFAULT_CONFIG, summarize
from verifier.contract import verify_request
from .run import table


SAMPLES = Path(__file__).with_name("generated50")
REQUIRED = dict(parse={}, connectivity={}, duplicate={}, static_collision={},
                wheel_count={"expected": 4}, alignment={}, mount={}, rotation={}, retention={},
                sweep={"target": "wheel_groups", "range_deg": 360})


def evaluate(row, dest, config, required=REQUIRED, visual=False):
    name = row["id"]
    folder = dest / name
    folder.mkdir(parents=True, exist_ok=True)
    model = copyfile(SAMPLES / f"{name}.ldr", folder / "model.ldr")
    request = dict(schema_version="0.1", request_id=uuid4().hex, candidate_id=f"phase1-{name}",
                   version=1, model_path=model.name, prompt=row["prompt"], required=required)
    if visual:
        # 仅对应这五组固定描述。底盘组没有指定颜色，黑色指轮子。
        preferred = {"appearance": {"min_score": 0.5}}
        for color in ("red", "blue", "yellow", "green"):
            if color in row["prompt"].split():
                preferred["body_color"] = {"value": color}
        request["preferred"] = preferred
    path = folder / "request.json"
    path.write_text(json.dumps(request, indent=2), encoding="utf-8")
    start = perf_counter()
    report = verify_request(path, config=config, views_dir=folder / "views" if visual else None)
    ms = round((perf_counter() - start) * 1000, 3)
    (folder / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False),
                                        encoding="utf-8")
    checks = {item["check"]: item for item in report["results"]}
    assert not report["unsupported"] and checks.keys() == required.keys() | request.get("preferred", {}).keys()
    states = {k: v["status"] for k, v in checks.items()}
    # 单独用原始 LDraw 的型号、平移和旋转复核同位姿重复，不依赖连接图和颜色。
    keys = [(f[14], *map(float, f[2:14])) for f in map(str.split, model.read_text().splitlines())]
    duplicates = [[i, j] for i, j in combinations(range(len(keys)), 2) if keys[i] == keys[j]]
    wheel = checks["wheel_count"]["evidence"][0]
    contacts = checks["static_collision"]["evidence"]
    measurements = {}
    if "stability" in checks:
        stable = checks["stability"]["evidence"][0]
        ground = checks["ground_contact"]["evidence"]
        measurements = {k: stable.get(k) for k in ("settled", "elapsed_s", "tilt_deg", "support_margin_ldu")}
        measurements.update(depends_on=stable.get("depends_on"),
                            clearance_ldu=next((e["clearance_ldu"] for e in ground if "clearance_ldu" in e), None),
                            lifted_surface_ids="|".join(str(e["surface_id"]) for e in ground
                                                       if e.get("code") == "WHEEL_LIFTED"))
    if "straight_roll" in checks:
        motion = checks["straight_roll"]["evidence"]
        measurements.update(roll_code=checks["straight_roll"]["code"],
                            distance_ldu=motion[0].get("distance_ldu"),
                            max_lateral_ldu=motion[0].get("max_lateral_ldu"),
                            max_yaw_deg=motion[0].get("max_yaw_deg"),
                            max_slip_ratio=max((e["slip_ratio"] for e in motion if "slip_ratio" in e), default=None))
    if visual:
        match = checks["appearance"]["evidence"][0]
        color = checks["body_color"]["evidence"][0] if "body_color" in checks else {}
        states.setdefault("body_color", "")
        measurements.update(appearance_code=checks["appearance"]["code"], appearance_score=match.get("score"),
                            color_code=checks["body_color"]["code"] if "body_color" in checks else "",
                            expected_color=color.get("expected"), observed_color=color.get("observed"),
                            expected_share=color.get("expected_share"))
    return dict(id=name, parts=len(keys), status=summarize({states[k] for k in required}), **states,
                reference_wheels=int(row["reference_wheels"]), observed_wheels=wheel.get("observed"),
                reference_duplicates=len(duplicates),
                duplicate_pairs_match=duplicates == [e["part_ids"] for e in checks["duplicate"]["evidence"]],
                collision_pairs=sum(e["status"] == "FAIL" for e in contacts),
                fit_pairs=sum(e["code"] == "WITHIN_FIT_TOLERANCE" for e in contacts),
                reasons="|".join(f"{k}={v['code']}" for k, v in checks.items() if k in required and v["status"] != "PASS"),
                elapsed_ms=ms, **measurements)


def metrics(rows, required=REQUIRED):
    # 只给有逐例参考的检查计算分类指标，阳性为违反该项要求。
    result = dict(n=len(rows), parts=sum(r["parts"] for r in rows),
                  counts={k: Counter(r[k] for r in rows) for k in ("status", *required)},
                  collision_pairs=sum(r["collision_pairs"] for r in rows),
                  fit_pairs=sum(r["fit_pairs"] for r in rows),
                  exact_wheels=sum(r["reference_wheels"] == r["observed_wheels"] for r in rows),
                  exact_duplicates=sum(r["duplicate_pairs_match"] for r in rows),
                  median_ms=round(median(r["elapsed_ms"] for r in rows), 3),
                  mean_ms=round(sum(r["elapsed_ms"] for r in rows) / len(rows), 3))
    result["status_rates"] = {s: result["counts"]["status"][s] / len(rows) for s in ("PASS", "FAIL", "UNKNOWN")}
    if "appearance" in rows[0]:
        result["preferred"] = {name: Counter(r[name] for r in rows if r[name]) for name in ("appearance", "body_color")}
        result["scored"] = sum(r["appearance_score"] is not None for r in rows)
    for name, key, expected in (("wheel_count", "reference_wheels", 4), ("duplicate", "reference_duplicates", 0)):
        counts = Counter((r[key] != expected, r[name]) for r in rows)
        tp, fp = counts[True, "FAIL"], counts[False, "FAIL"]
        faulty = sum(r[key] != expected for r in rows)
        result[name] = dict(faults=faulty, detected=tp, false_reject=fp, false_pass=counts[True, "PASS"],
                            false_pass_rate=counts[True, "PASS"] / faulty,
                            unknown=sum(r[name] == "UNKNOWN" for r in rows),
                            precision=tp / (tp + fp) if tp + fp else None, recall=tp / faulty,
                            f1=2 * tp / (tp + fp + faulty))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--gravity", action="store_true", help="同时运行稳定性、接地与底盘间隙检查")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--roll", action="store_true", help="追加阶段二及阶段三直行滚动")
    parser.add_argument("--visual", action="store_true", help="运行阶段一至四，保存四视图和外观偏好证据")
    args = parser.parse_args()
    required = REQUIRED | {"stability": {}, "ground_contact": {}} if args.gravity else REQUIRED
    dest = args.out or Path("output/phase2-50/reports" if args.gravity else "output/phase1-50/reports")
    if args.roll or args.visual:
        required = REQUIRED | {"stability": {}, "ground_contact": {}, "straight_roll": {}}
        dest = args.out or Path("output/phase4-50/reports" if args.visual else "output/phase3-50/reports")
    with (SAMPLES / "index.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = [evaluate(row, dest, args.config, required, args.visual) for row in csv.DictReader(file)]
    table(dest / "results.csv", rows)
    data = json.dumps(metrics(rows, required), indent=2, allow_nan=False)
    (dest / "metrics.json").write_text(data, encoding="utf-8")
    print(data)
