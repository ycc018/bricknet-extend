"""用实际 GLB 三角面复核穿插点，分解固定 50 个装配的必检结论。"""

import csv
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
from bricknet.collision import data_dir

from experiments.phase1.generated import SAMPLES
from experiments.phase1.run import table
from verifier import summarize
from verifier.topology import parse_model


OUT = Path("output/phase5")
# 阶段一的六向射线未能确认以下四处。手工从交叠区水平截面选点，仅用于复核。
SECTION_POINTS = {
    ("14", 35, 39): [-87.5, -31.117, 66],
    ("17", 31, 34): [-10, -23, 42],
    ("48", 14, 31): [140, -58, -30],
    ("48", 19, 35): [140, -58, 30],
}


@lru_cache(maxsize=256)
def triangles(stem):
    import trimesh

    scene = trimesh.load_scene(data_dir() / "glb" / f"{stem}.glb", process=False)
    return np.concatenate([m.triangles[:, ::-1] for m in scene.geometry.values()]) * [1, 1, -1]


def measure(mesh, point):
    """三角面有向立体角之和除以 4π 为绕数。非封闭网格仅作旁证。"""
    import trimesh

    a, b, c = np.moveaxis(mesh - point, 1, 0)
    la, lb, lc = [np.linalg.norm(v, axis=1) for v in (a, b, c)]
    num = (a * np.cross(b, c)).sum(1)
    den = la * lb * lc + (a * b).sum(1) * lc + (b * c).sum(1) * la + (c * a).sum(1) * lb
    winding = np.arctan2(num, den).sum() / (2 * np.pi)
    nearest = trimesh.triangles.closest_point(mesh, np.broadcast_to(point, (len(mesh), 3)))
    return float(winding), float(np.linalg.norm(nearest - point, axis=1).min())


def contacts(name, graph, evidence, points):
    for e in evidence:
        if e["code"] != "STATIC_COLLISION":
            continue
        i, j = e["part_ids"]
        key = (name, i, j)
        saved = points[key]
        assert e["models"] == [saved["model_i"], saved["model_j"]]
        point = json.loads(saved["point_ldu"]) if saved["point_ldu"] else SECTION_POINTS[key]
        values = []
        for idx, stem in zip((i, j), e["models"]):
            pose = graph.transforms[idx]
            local = (point - pose[:3, 3]) @ pose[:3, :3]
            values.append(measure(triangles(stem), local))
        (wi, di), (wj, dj) = values
        yield dict(id=name, i=i, j=j, model_i=e["models"][0], model_j=e["models"][1],
                   category=e["category"], duplicate=e["duplicate"], penetration_ldu=e["penetration_ldu"],
                   tolerance_ldu=e["tolerance_ldu"], source="ray" if saved["point_ldu"] else "section",
                   point_ldu=json.dumps(point), winding_i=wi, winding_j=wj, clearance_ldu=min(di, dj),
                   supported=min(wi, wj) > 0.5 and min(di, dj) > 0.1)


def verdict(checks):
    """只按必检判定。先分出静态穿插，再列其余失败，避免重复计数。"""
    failed = [k for k, v in checks.items() if v["status"] == "FAIL"]
    priority = ["static_collision", "wheel_count", "ground_contact"]
    group = next((k for k in priority if k in failed), failed[0] if failed else "")
    retention = checks["retention"]
    reasons = sorted({e.get("cause", e["code"]) for e in retention["evidence"]})
    states = {v["status"] for v in checks.values()}
    remaining = {v["status"] for k, v in checks.items() if k != "retention"}
    return dict(status=summarize(states), first_failure=group, failures="|".join(failed),
                unknown="|".join(k for k, v in checks.items() if v["status"] == "UNKNOWN"),
                skipped="|".join(k for k, v in checks.items() if v["status"] == "SKIPPED"),
                retention_status=retention["status"], retention_code=retention["code"],
                retention_details="|".join(reasons), without_retention=summarize(remaining))


if __name__ == "__main__":
    with Path("output/phase1-50/reports/surface.csv").open(encoding="utf-8-sig", newline="") as f:
        points = {(r["id"], int(r["i"]), int(r["j"])): r for r in csv.DictReader(f) if r["code"] == "STATIC_COLLISION"}
    rows, pairs = [], []
    for model in sorted(SAMPLES.glob("*.ldr")):
        name = model.stem
        folder = OUT / "reports" / name
        q = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        r = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert (folder / q["model_path"]).read_bytes() == model.read_bytes()
        checks = {v["check"]: v for v in r["results"] if v["check"] in q["required"]}
        assert checks.keys() == q["required"].keys()
        graph, _ = parse_model(model.read_text())
        hits = list(contacts(name, graph, checks["static_collision"]["evidence"], points))
        pairs.extend(hits)
        ordinary = [p for p in hits if p["supported"] and p["category"] == "rigid" and not p["duplicate"]]
        best = max(ordinary, key=lambda p: p["clearance_ldu"], default=None)
        rows.append(dict(id=name, **verdict(checks), wheel_count=checks["wheel_count"]["evidence"][0]["observed"],
                         collisions=len(hits), supported=sum(p["supported"] for p in hits),
                         witness_pair=f"{best['i']}|{best['j']}" if best else "",
                         clearance_ldu=best["clearance_ldu"] if best else None))
    assert {(p["id"], p["i"], p["j"]) for p in pairs} == points.keys()
    table(OUT / "contacts.csv", pairs)
    table(OUT / "audit.csv", rows)
    summary = {k: Counter(r[k] for r in rows) for k in ("status", "without_retention", "retention_code")}
    summary.update(blockers=Counter(r["first_failure"] or r["status"] for r in rows),
                   pairs=len(pairs), supported=sum(p["supported"] for p in pairs),
                   strong_models=sum(r["clearance_ldu"] is not None and r["clearance_ldu"] > 0.5001 for r in rows))
    data = json.dumps(summary, indent=2)
    (OUT / "audit.json").write_text(data, encoding="utf-8")
    print(data)
