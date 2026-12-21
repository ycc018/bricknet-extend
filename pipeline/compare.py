"""Optional portable, offline side-by-side view of the actual decision output."""

import json
from pathlib import Path

from decision.contract import require
from decision.mechanical_viewer import collision_mesh

from .files import _write


def build(engine, search):
    cid = search["candidate_id"]
    versions = engine.pool.candidates[cid]["versions"]
    original = search["parent_version"]
    models, meshes = [], {}
    picks = {}
    for role, trial in search["picks"].items():
        picks.setdefault(int(trial), role)
    selected = {x["trial"]: x for x in search["solutions"] if x.get("version")}
    order = [(original, {}, "original")]
    for trial, role in picks.items():
        if trial in selected:
            metrics = selected[trial]
            order.append((metrics["version"], metrics, role))
    for version, metrics, role in order:
        row = versions[str(version)]
        report = row["local"]["report"]
        mapping = metrics.get("mapping", list(range(len(report["parts"]))))
        parts = []
        for number, line, stem in zip(mapping, row["ldr"].splitlines(), report["parts"], strict=True):
            fields = line.split()
            require(len(fields) == 15 and fields[-1] == stem + ".dat", "网格和装配不匹配")
            meshes[stem] = collision_mesh(stem)
            parts.append({"number": number, "stem": stem, "pose": list(map(float, fields[2:14]))})
        hits = report["checks"]["static_collision"]["collisions"]
        status = row["local"]["classification"]
        models.append(
            {
                "version": version,
                "role": role,
                "path": row["model_path"],
                "parts": parts,
                "pending": status["pending"],
                "failed": status["failed"],
                "faults": [{"parts": [mapping[i] for i in h["parts"]], "depth": h["depth_ldu"]} for h in hits],
                "metrics": metrics,
            }
        )
    return {"candidate": cid, "complete": search["complete"], "meshes": meshes, "models": models}


def emit(engine, directory):
    pages = []
    template = Path(__file__).with_name("compare.html").read_text(encoding="utf-8")
    for search in engine.state["searches"]:
        if not search["picks"]:
            continue
        data = build(engine, search)
        if len(data["models"]) < 2:
            continue
        page = directory / f"compare-{data['candidate']}.html"
        block = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        _write(page, template.replace("__RESULTS__", block.replace("<", r"\u003c")))
        pages.append(page)
    return pages
