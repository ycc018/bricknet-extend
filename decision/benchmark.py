"""Replay frozen failing cars separately. No model downloads and no synthetic passes."""

import argparse
import json
from collections import Counter
from pathlib import Path

from pipeline.controller import Engine, Limits
from repair.search import describe

from .contract import require
from .mechanical_study import load_models
from .repairability import RepairStudy


def evaluate(row, trials):
    study = RepairStudy(row["text"])
    engine = Engine("replay", "四轮直行小车", limits=Limits(trials=trials))
    cid, _ = engine.add(row["case"], study.ldr, study.text)
    result = engine.run()
    before = engine.pool.candidates[cid]["versions"]["1"]["local"]
    findings = describe(before["report"])["findings"]
    search = result["searches"][0] if result["searches"] else {}
    metrics = next((x for x in search.get("solutions", []) if x.get("version") == 2), {})
    require(result["used"]["trials"] <= trials, "超出试装预算")
    require(before["classification"]["outcome"] == "FAILED", "样本并非原始失败车")
    return {
        "case": row["case"],
        "group": row["group"],
        "original": before["classification"]["outcome"],
        "faults": dict(Counter(x["category"] for x in findings)),
        "trials": result["used"]["trials"],
        "checks": result["used"]["checks"],
        "status": result["status"],
        "reason": result["reason"],
        "candidate": result["candidates"][0]["outcome"],
        "accepted": len(result["accepted"]),
        "solutions": len(search.get("solutions", [])),
        "route": metrics.get("route"),
        "stop": search.get("stop_reason"),
        "complete": search.get("complete"),
    }


def summarize(rows):
    require(rows and len({r["case"] for r in rows}) == len(rows), "缺少样本或样本重复")
    require(not any(r["accepted"] or r["candidate"] == "ELIGIBLE" for r in rows), "仅本地阶段一不能判为合格")
    categories = Counter()
    for r in rows:
        categories.update(r["faults"])
    return {
        "cases": len(rows),
        "groups": len({r["group"] for r in rows}),
        "screened_cars": sum(r["solutions"] > 0 for r in rows),
        "eligible_cars": sum(r["accepted"] for r in rows),
        "trials": sum(r["trials"] for r in rows),
        "checks": sum(r["checks"] for r in rows),
        "preferred_route_by_car": dict(Counter(r["route"] for r in rows if r["route"])),
        "stop_reasons": dict(Counter(r["stop"] for r in rows)),
        "faults": dict(categories),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, default=100)
    args = parser.parse_args()
    rows = []
    cases = load_models()
    require(args.trials > 0, "每车试装上限应大于 0")
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "cars.jsonl").open("x", encoding="utf-8") as log:
        for i, case in enumerate(cases, 1):
            row = evaluate(case, args.trials)
            print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=log, flush=True)
            print(f"{i}/{len(cases)}  {row['case']}  {row['candidate']}", flush=True)
            rows.append(row)
    summary = dict(max_trials_per_car=args.trials, **summarize(rows))
    text = json.dumps(summary, indent=2, ensure_ascii=False)
    (args.output / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
