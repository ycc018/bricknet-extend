"""Replay all 50 saved vehicles, before and after a bounded repair budget.

One original per task, never resample a failed car. Reuse the submitted first
report as the unmodified control. This is a development regression cohort.
"""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from html import escape
from io import StringIO
from pathlib import Path

from decision.catalog import ACTIONS
from decision.contract import REQUIRED, read, require
from pipeline.controller import Engine, Limits
from pipeline.dashboard import publish
from pipeline.files import _json, _write, load
from pipeline.runtime import drive
from pipeline.summary import CHECKS

DATA = Path(__file__).resolve().parent / "phase1" / "generated50"


def sources():
    with (DATA / "index.csv").open(encoding="utf-8-sig", newline="") as src:
        entries = list(csv.DictReader(src))
    ids = [row["id"] for row in entries]
    require(ids == [f"{i:02}" for i in range(1, 51)], "样本编号缺失、重复或顺序发生变化")
    return {row["id"]: dict(path=DATA / (row["id"] + ".ldr"), prompt=row["prompt"]) for row in entries}


def _digest():
    base = DATA.parents[2]
    files = [
        p
        for d in (
            "assembly",
            "candidate_pool",
            "repair",
            "decision",
            "verifier",
            "pipeline",
            "generators",
            "requirements_parser",
        )
        for p in sorted((base / d).glob("*.py"))
        if p.name
        not in {
            "launcher.py",
            "gallery.py",
            "portable.py",
            "summary.py",
            "cli.py",
            "dashboard.py",
            "doctor.py",
            "geometry.py",
            "__main__.py",
        }
    ]
    files += [base / "verifier/config.yaml", base / "decision/car_task.json", Path(__file__)]
    files += [DATA / "index.csv", *sorted(DATA.glob("*.ldr"))]
    digest = sha256()
    for path in files:
        digest.update(path.resolve().relative_to(base).as_posix().encode() + b"\0")
        digest.update(path.read_text(encoding="utf-8").encode("utf-8") + b"\0")
    return digest.hexdigest()


def _case(folder, key, sample, limits):
    original = sample["path"].read_text(encoding="utf-8-sig")
    if folder.exists():
        engine = load(folder)
        require(
            engine.limits == limits
            and engine.pool.state["prompt"] == sample["prompt"]
            and list(engine.pool.candidates) == ["C01"]
            and engine.pool.candidates["C01"]["versions"]["1"]["ldr"] == original,
            f"{key} 的原车、配置或候选数量已变化",
        )
    else:
        engine = Engine("fixed-" + key, sample["prompt"], limits=limits, preferences={})
        engine.add(key, original)
    if engine.state["status"] not in ("DELIVERED", "STOPPED"):
        drive(engine, folder)
    data = engine.result()
    require(data["status"] in ("DELIVERED", "STOPPED") and not data["requests"], f"{key} 验证未结束")
    publish(folder)
    first = engine.pool.candidates["C01"]["versions"]["1"]
    first = first | first["requests"][first["active_request_id"]]
    last = engine.pool.current("C01")

    def passed(model):
        report = model["report"]
        require(report is not None, "样本未执行首次综合验证")
        return sum(row["check"] in REQUIRED and row["status"] == "PASS" for row in report["results"])

    a, b = passed(first), passed(last)
    require((b == len(REQUIRED)) == (data["status"] == "DELIVERED"), "入选与综合检查不一致")
    return dict(
        id=key,
        source_sha256=first["sha256"],
        final_sha256=last["sha256"],
        original_checks=a,
        final_checks=b,
        original=first["classification"]["outcome"],
        final=last["classification"]["outcome"],
        status=data["status"],
        version=last["version"],
        operations=[x["action"] for x in data.get("edits", [])],
        reverts=sum(x["action"] == "REVERT_EDIT" for x in data["events"]),
        reports=len(data["reports"]),
        unresolved=last["classification"]["failed"] + last["classification"]["pending"],
        diagnoses=sorted({r["rule"] for r in data["diagnoses"][first["active_request_id"]]}),
    )


def summarize(cases):
    return dict(
        n=len(cases),
        original_passed_items=sum(x["original_checks"] for x in cases),
        final_passed_items=sum(x["final_checks"] for x in cases),
        original_pass=sum(x["original_checks"] == len(REQUIRED) for x in cases),
        final_pass=sum(x["status"] == "DELIVERED" for x in cases),
        attempted=sum(bool(x["operations"]) for x in cases),
        improved=sum(x["final_checks"] > x["original_checks"] for x in cases),
        regressed=sum(x["final_checks"] < x["original_checks"] for x in cases),
        reports=sum(x["reports"] for x in cases),
        reverts=sum(x["reverts"] for x in cases),
        operations=dict(Counter(op for x in cases for op in x["operations"])),
        unresolved=dict(Counter(k for x in cases for k in x["unresolved"])),
    )


def _export(folder, manifest, cases, *, title, note, skipped=()):
    summary = summarize(cases)
    summary.update(
        total_attempts=len(cases) + len(skipped), decode_errors=dict(Counter(row["error"] for row in skipped))
    )
    result = {"manifest": manifest, "summary": summary, "cases": cases, "skipped": list(skipped)}
    _json(folder / "results.json", result)
    csv_text = StringIO(newline="")
    fields = list(
        dict.fromkeys([*(cases[0] if cases else {"id": ""}), *(skipped[0] if skipped else {}), "error"])
    )
    writer = csv.DictWriter(csv_text, fieldnames=fields)
    writer.writeheader()
    for row in sorted([*cases, *skipped], key=lambda x: x["id"]):
        writer.writerow(
            {k: " | ".join(v) if isinstance(v, list) else v for k, v in row.items() if k in fields}
        )
    _write(folder / "results.csv", "\ufeff" + csv_text.getvalue())

    def names(data, lookup):
        return escape("、".join(lookup.get(x, x) for x in data) or "—")

    def gauge(n):
        return f'<meter min="0" max="{len(REQUIRED)}" value="{n}"></meter> {n}/{len(REQUIRED)}'

    total = len(cases) + len(skipped)
    rows = []
    for row in sorted([*cases, *skipped], key=lambda r: r["id"]):
        key = row["id"]
        require(key.isascii() and key.isdecimal(), "样本编号不合法")
        if "error" in row:
            rows.append(
                f'<tr><td>{key}</td><td colspan="4">未得到完整装配 · {escape(row["error"])}</td></tr>'
            )
            continue
        passed = row["status"] == "DELIVERED"
        verdict = "<b>通过</b>" if passed else names(row["unresolved"], CHECKS)
        rows.append(
            f'<tr><td><a href="{key}/index.html">{key} ↗</a></td>'
            f"<td>{gauge(row['original_checks'])}</td><td>{gauge(row['final_checks'])}</td>"
            f"<td>{names(row['operations'], ACTIONS)}</td><td>{verdict}</td></tr>"
        )
    template = Path(__file__).with_name("study.html").read_text(encoding="utf8")
    _write(
        folder / "index.html",
        template.format(
            title=escape(title),
            note=escape(note),
            total=total,
            skipped=len(skipped),
            rows="".join(rows),
            **summary,
        ),
    )
    return result


def run(folder, *, ids=None, trials=5, resume=False):
    folder = Path(folder)
    all_cases = sources()
    ids = list(all_cases) if ids is None else list(ids)
    require(ids and len(ids) == len(set(ids)) and set(ids) <= all_cases.keys(), "样本编号重复或无效")
    limits = Limits(external_first=True, mechanical=True, trials=trials, checks=trials + 1)
    manifest = dict(version=1, trials=trials, code=_digest(), ids=ids)
    if folder.exists():
        require(
            resume and (folder / "study.json").is_file() and read(folder / "study.json") == manifest,
            "实验目录存在，请使用新目录。续跑需要相同的输入、预算和代码",
        )
    else:
        folder.mkdir(parents=True)
        _json(folder / "study.json", manifest)
    cases = []
    for key in ids:
        require((folder / key).resolve().is_relative_to(folder.resolve()), "实验目录无效")
        row = _case(folder / key, key, all_cases[key], limits)
        cases.append(row)
        print(f"{key}  {row['original_checks']:2} → {row['final_checks']:2}   {row['status']}", flush=True)
    return _export(
        folder,
        manifest,
        cases,
        title="历史车辆回归测试",
        note="这些样本参与过修复规则的开发，用于检查功能变化。",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="对固定的 50 个生成样本逐车回放和机械改装")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    print(run(args.out, trials=args.trials, resume=args.resume)["summary"])
