"""从仓库根目录执行 python -m experiments.phase1.run。只在开发集上筛选参数。"""

import argparse
import csv
import json
import sys
import tempfile
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter

import yaml

from verifier import DEFAULT_CONFIG, verify
from .cases import cases


GRID = {
    "static_tolerance_ldu": [0.25, 0.5, 0.75, 1, 1.5, 2],
    "motion_tolerance_ldu": [0.1, 0.25, 0.5, 1, 1.5, 2],
    "axis_angle_tolerance_deg": [0.5, 1, 2, 3, 5],
    "axis_offset_tolerance_ldu": [0.25, 0.5, 1, 1.5, 2],
    "min_cross_engagement_ldu": [2, 4, 6, 8, 10],
    "min_cross_engagement_ratio": [0.2, 0.35, 0.5, 0.75, 0.9],
    "max_axial_play_ldu": [2, 3, 5, 8, 12],
    "clip_overhang_tolerance_ldu": [0, 0.25, 0.5, 1, 1.5],
    "rotation_step_deg": [0.5, 1, 2, 5, 10],
    "axial_step_ldu": [0.5, 1, 2, 4, 8],
}


def table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def observations(report):
    checks = report["checks"]
    evidence = {key for key, check in checks.items() if check["status"] == "FAIL"}
    if checks["parse"]["status"] != "PASS":
        return evidence | {checks["parse"]["reason"]}, None, None
    for edge in report["connections"]:
        if "reason" in edge:
            evidence.add(edge["reason"])
        if "reason" in edge.get("clip_fit", {}):
            evidence.add(edge["clip_fit"]["reason"])
    joints = [j for j in report["joints"] if j["target"]]
    angles, plays = [], []
    for j in joints:
        rotation, axial = j["rotation"], j["axial"]
        for item in (j, rotation, axial, axial.get("negative", {}), axial.get("positive", {})):
            if "reason" in item:
                evidence.add(item["reason"])
        if "first_blocked_deg" in rotation:
            angles.append(rotation["first_blocked_deg"])
        if "axial_play_ldu" in axial:
            plays.append(axial["axial_play_ldu"])
    if joints and all(j["status"] == "PASS" for j in joints):
        evidence.add("free")
        if len(joints) == 2 and all(len(j["wheels"]) == 2 for j in joints):
            evidence.add("two_axles")
    return evidence, min(angles, default=None), max(plays, default=None)


def evaluate(rows, config, folder=None):
    results = []
    if folder:
        folder.mkdir(exist_ok=True, parents=True)
    for row in rows:
        start = perf_counter()
        report = verify(row["ldr"], required_wheels=row["wheels"], config=config)
        ms = round((perf_counter() - start) * 1000, 3)
        evidence, angle, play = observations(report)
        results.append(dict(id=row["id"], expected=row["expected"], predicted=report["status"],
                            target=row["target"], target_hit=row["target"] in evidence,
                            evidence="|".join(sorted(evidence)), first_blocked_deg=angle,
                            max_play_ldu=play, elapsed_ms=ms))
        if folder:
            (folder / (row["id"] + ".json")).write_text(
                json.dumps(report, allow_nan=False, indent=2, ensure_ascii=False), encoding="utf-8")
    return results


def summary(results):
    counts = Counter((r["expected"], r["predicted"]) for r in results)
    tp = counts["FAIL", "FAIL"]
    fp = counts["PASS", "FAIL"]
    faulty = sum(r["expected"] == "FAIL" for r in results)
    missed = faulty - tp
    return dict(n=len(results), correct=sum(r["predicted"] == r["expected"] for r in results),
                false_pass=counts["FAIL", "PASS"], false_reject=fp, fault_unknown=counts["FAIL", "UNKNOWN"],
                valid_unknown=counts["PASS", "UNKNOWN"], review_pass=counts["UNKNOWN", "PASS"],
                review_fail=counts["UNKNOWN", "FAIL"], unknown=sum(r["predicted"] == "UNKNOWN" for r in results),
                evidence_miss=sum(not r["target_hit"] for r in results),
                precision=tp / (tp + fp) if tp + fp else None, recall=tp / faulty,
                f1=2 * tp / (2 * tp + fp + missed), false_pass_rate=counts["FAIL", "PASS"] / faulty,
                median_ms=round(median(r["elapsed_ms"] for r in results), 3),
                mean_ms=round(sum(r["elapsed_ms"] for r in results) / len(results), 3))


def improvements(results, baseline):
    """只接受有对应证据的纠错，禁止牺牲别的样本或丢失已有诊断。"""
    gains = 0
    for new, old in zip(results, baseline, strict=True):
        correct = new["predicted"] == new["expected"] and new["target_hit"]
        if (old["target_hit"] and not new["target_hit"]) or (
                old["predicted"] != new["predicted"] and not correct):
            return -1
        if correct and (old["predicted"] != old["expected"] or not old["target_hit"]):
            gains += 1
    return gains


def calibrate(rows, base, dest, baseline):
    changes, scores, all_runs = {}, [], []
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "trial.yaml"
        for key, values in GRID.items():
            trials = []
            for val in sorted(set(values) | {base[key]}):
                if val == base[key]:
                    result = baseline
                else:
                    config.write_text(yaml.safe_dump({key: val}), encoding="utf-8")
                    result = evaluate(rows, config)
                trials.append(dict(parameter=key, value=val, gains=improvements(result, baseline), **summary(result)))
                all_runs.extend(dict(parameter=key, value=val, **r) for r in result)
            best = min(trials, key=lambda t: (-t["gains"], abs(t["value"] - base[key])))
            if best["value"] != base[key]:
                changes[key] = best["value"]
            scores.extend(trials)
            print(key, "=>", best["value"], flush=True)
    table(dest / "sensitivity.csv", scores)
    table(dest / "dev-trials.csv", all_runs)
    # 单因素首选值组合后重新验证，未整体改善时不采用。
    config = dest / "candidate.yaml"
    config.write_text(yaml.safe_dump(base | changes, sort_keys=False), encoding="utf-8")
    if improvements(evaluate(rows, config), baseline) <= 0:
        config.write_text(yaml.safe_dump(base, sort_keys=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("output/calibration"))
    parser.add_argument("--dev-only", action="store_true", help="只跑开发集并冻结候选参数")
    parser.add_argument("--test-only", action="store_true", help="读取已有候选，单独在留出集上复测")
    args = parser.parse_args()
    if args.dev_only and args.test_only:
        parser.error("请只选择一个实验阶段")
    dest = args.out
    dest.mkdir(parents=True, exist_ok=True)
    base = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if args.test_only:
        # 复测用开发阶段已落盘的装配与标签，不重新生成留出样本。
        if base != json.loads((dest / "environment.json").read_text(encoding="utf-8"))["baseline"]:
            parser.error("默认参数已改变，请重新运行开发阶段")
        with (dest / "manifest.csv").open(encoding="utf-8-sig", newline="") as file:
            sets = {"test": [dict(row, wheels=int(row["wheels"]) if row["wheels"] else None,
                                  ldr=(dest / row["model"]).read_text(encoding="utf-8"))
                             for row in csv.DictReader(file) if row["split"] == "test"]}
    else:
        sets = {split: cases(split) for split in ("dev", "test")}
        for key in ("family", "ldr"):
            assert {r[key] for r in sets["dev"]}.isdisjoint(r[key] for r in sets["test"])
        meta = dict(python=sys.version, packages={k: version(k) for k in
                    ["bricknet", "pybullet", "numpy", "scipy", "networkx", "pyyaml"]}, baseline=base)
        (dest / "environment.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        manifest = []
        for split, rows in sets.items():
            (dest / "models" / split).mkdir(parents=True, exist_ok=True)
            for row in rows:
                file = Path("models") / split / (row["id"] + ".ldr")
                (dest / file).write_text(row["ldr"], encoding="utf-8")
                manifest.append({k: v for k, v in row.items() if k != "ldr"} | {"model": file.as_posix()})
        table(dest / "manifest.csv", manifest)
    # 预热底层库和碰撞网格，不将首次加载计入单模型耗时。
    verify(next(iter(sets.values()))[0]["ldr"])
    for split, rows in sets.items():
        if split == "test" and args.dev_only:
            continue
        first = evaluate(rows, DEFAULT_CONFIG, dest / split / "baseline")
        if split == "dev":
            calibrate(rows, base, dest, first)
        second = evaluate(rows, dest / "candidate.yaml", dest / split / "candidate")
        # 加密采样仅检查数值分辨率，不参与选参，也不作为物理真值。
        dense = yaml.safe_load((dest / "candidate.yaml").read_text(encoding="utf-8"))
        dense.update(rotation_step_deg=0.25, axial_step_ldu=0.25)
        config = dest / "dense.yaml"
        config.write_text(yaml.safe_dump(dense, sort_keys=False), encoding="utf-8")
        profiles = [("baseline", first), ("candidate", second),
                    ("dense", evaluate(rows, config, dest / split / "dense"))]
        for name, result in profiles:
            table(dest / split / (name + ".csv"), result)
            print(split, name, summary(result), flush=True)
        table(dest / split / "metrics.csv", [dict(profile=name, **summary(results))
              for name, results in profiles])


if __name__ == "__main__":
    main()
