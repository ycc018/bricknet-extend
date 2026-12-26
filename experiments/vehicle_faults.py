"""Matched controls and single-fault injections for the mechanical repair policy."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

from decision.contract import read, require
from experiments.showcase import PROMPTS
from experiments.vehicle_study import _case, _digest, _export
from generators.builder import Builder
from pipeline.controller import Limits
from pipeline.files import _json, _write


def same_parts(first, second):
    """Compare LDraw placements with multiplicity, ignoring order and whitespace."""

    def inventory(ldr):
        return Counter(tuple(line.split()) for line in ldr.splitlines() if line.startswith("1 "))

    return inventory(first) == inventory(second)


def samples(*, offset=0):
    require(type(offset) is int and 0 <= offset < 4, "轮位偏移必须为 0 至 3 的整数")
    build = Builder()
    count = 0
    for i, (kind, prompt) in enumerate(PROMPTS.items()):
        for j, seed in enumerate((7202, 7203)):
            vehicle = build(prompt, "", seed)
            lines = vehicle["ldr"].splitlines()
            slot = (2 * i + j + offset) % 4
            tires = [line for line in lines if line.endswith(" 3483.dat")]
            require(len(tires) == 4, "检查车辆轮位数")
            tire = tires[slot]
            hub = next(
                line
                for line in lines
                if line.endswith(" 3482.dat") and line.split()[2:5] == tire.split()[2:5]
            )
            bearings = [line for line in lines if line.endswith(" 3700.dat")]
            bearing = bearings[(2 * i + j + offset) % len(bearings)]
            copy = [lines[0], bearings[0], bearings[-1], lines[-1]][offset]
            for fault, model in [
                ("CONTROL", lines),
                (
                    "REPLACE_BEARING",
                    [p.replace("3700.dat", "32064b.dat") if p == bearing else p for p in lines],
                ),
                ("DEDUPLICATE", lines + [copy]),
                ("ADD_WHEEL", [p for p in lines if p not in (tire, hub)]),
                ("ADD_TYRE", [p for p in lines if p != tire]),
            ]:
                count += 1
                yield dict(
                    id=f"{count:02d}",
                    fault=fault,
                    kind=kind,
                    wheelbase=vehicle["design"]["wheelbase_ldu"],
                    prompt=prompt,
                    ldr="\n".join(model) + "\n",
                    reference=vehicle["ldr"],
                )


def run(folder, *, ids=None, resume=False, offset=0):
    folder = Path(folder)
    items = {row["id"]: row for row in samples(offset=offset)}
    ids = list(items) if ids is None else list(ids)
    require(ids and len(ids) == len(set(ids)) and set(ids) <= items.keys(), "样本编号重复或无效")
    module = Path(__file__).read_text(encoding="utf8")
    cohort = "".join(row["prompt"] + "\0" + row["ldr"] for row in items.values())
    manifest = dict(
        version=1,
        offset=offset,
        trials=1,
        ids=ids,
        code=_digest(),
        cohort=sha256((module + "\0" + cohort).encode("utf8")).hexdigest(),
    )
    if folder.exists():
        require(
            resume and (folder / "study.json").is_file() and read(folder / "study.json") == manifest,
            "请使用新目录。续跑需要相同的输入、预算和代码",
        )
    else:
        folder.mkdir(parents=True)
        _json(folder / "study.json", manifest)

    limits = Limits(external_first=True, mechanical=True, trials=1, checks=2)
    cases = []
    for key in ids:
        row = items[key]
        path = folder / "inputs" / (key + ".ldr")
        require(
            path.resolve().is_relative_to(folder.resolve())
            and (folder / key).resolve().is_relative_to(folder.resolve()),
            "实验目录无效",
        )
        _write(path, row["ldr"])
        # Only the mutated model and the original prompt go into the decision pipeline.
        result = _case(folder / key, key, dict(path=path, prompt=row["prompt"]), limits)
        final = folder / key / "C01" / f"v{result['version']}" / "model.ldr"
        correct = [] if row["fault"] == "CONTROL" else [row["fault"]]
        result.update(
            kind=row["kind"],
            wheelbase=row["wheelbase"],
            fault=row["fault"],
            expected_action=result["operations"] == correct,
            restored=same_parts(row["reference"], final.read_text(encoding="utf8")),
        )
        cases.append(result)
        print(key, row["kind"], row["fault"], result["status"], result["restored"], flush=True)
    clean = [r for r in cases if r["fault"] == "CONTROL"]
    faulty = [r for r in cases if r["fault"] != "CONTROL"]
    note = (
        f"同一底盘系列的对照实验。正常车 {len(clean)} 辆，未改动 {sum(not r['operations'] for r in clean)} 辆。"
        f"单故障车 {len(faulty)} 辆，首次就选对操作 {sum(r['expected_action'] for r in faulty)} 辆，"
        f"恢复原始装配 {sum(r['restored'] for r in faulty)} 辆。每辆只允许一次修复。"
        "这些故障由程序植入，不代表自由生成时的故障分布。"
    )
    return _export(folder, manifest, cases, title="单故障修复与正常车对照", note=note)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="对五种结构化车型做机械故障注入和正常车对照")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--offset", type=int, choices=range(4), default=0, help="移动目标轮位、支承与重复件")
    args = parser.parse_args()
    print(run(args.out, resume=args.resume, offset=args.offset)["summary"])
