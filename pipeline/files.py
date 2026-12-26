"""Task files are local and portable. Never use an incoming report to select file paths."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from decision.contract import loads, read, require

from .controller import Engine


def _record(folder, record):
    require(type(record) is dict, "候选记录应为对象")
    for key in ("no_eos", "truncated"):
        require(type(record.get(key, False)) is bool and not record.get(key), "NO_EOS")
    if "text" in record:
        from decision.repairability import RepairStudy

        text = record["text"]
        require(isinstance(text, str) and text.strip(), "缺少生成序列")
        study = RepairStudy(text.replace("\r\n", "\n"))
        return study.ldr, study.text
    name = record.get("ldr")
    require(isinstance(name, str) and name.lower().endswith(".ldr"), "需要 text 或相对 ldr 路径")
    path = (folder / name).resolve()
    require(not Path(name).is_absolute() and path.is_relative_to(folder.resolve()), "模型路径超出输入目录")
    return path.read_text(encoding="utf-8-sig"), None


def inputs(paths):
    """Reject a bad sample individually, but never combine different generation tasks."""
    models, invalid, captions = [], [], set()
    for path in paths:
        text = path.read_text(encoding="utf-8-sig")
        suffix = path.suffix.lower()
        require(suffix in (".ldr", ".path", ".jsonl"), "仅支持 .path / .ldr / .jsonl")
        entries = enumerate(text.splitlines(), 1) if suffix == ".jsonl" else [(None, text)]
        for number, line in entries:
            source = path.name + (f"#{number}" if number else "")
            try:
                row = loads(line) if number else {"text": line}
                if suffix == ".ldr":
                    ldr, sequence = text, None
                else:
                    ldr, sequence = _record(path.parent, row)
                require(ldr.strip(), "空装配")
                if row.get("caption") is not None:
                    require(isinstance(row["caption"], str) and row["caption"].strip(), "描述格式无效")
                    captions.add(row["caption"].strip())
                if "id" in row:
                    source += f" ({row['id']})"
                models.append((source, ldr, sequence))
            except (ValueError, OSError) as exc:
                invalid.append({"source": source, "reason": str(exc)})
    require(len(captions) <= 1, "本次输入含不同的生成描述，请分任务运行")
    return models, invalid, next(iter(captions), None)


def _write(path, text):
    _write_bytes(path, text.encode("utf-8"))


def _write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    tmp = Path(f.name)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _json(path, data):
    _write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _validate_models(folder, pool):
    for car in pool.candidates.values():
        for row in car["versions"].values():
            path = folder / row["model_path"]
            require(
                path.is_file() and path.read_bytes() == row["ldr"].encode("utf-8"),
                "模型已变化或丢失 " + row["model_path"],
            )
            if row["sequence"]:
                require(
                    path.with_suffix(".path").read_bytes() == row["sequence"].encode("utf-8"),
                    "生成序列已变化 " + row["model_path"],
                )
            if row["active_request_id"]:
                rid = row["active_request_id"]
                entry = row["requests"][rid]
                require(
                    read(folder / "requests" / f"{rid}.json") == entry["request"],
                    "外发请求已变化 " + rid,
                )
                if entry["report"] is not None:
                    require(
                        read(folder / "reports" / f"{rid}.json") == entry["report"],
                        "已保存的报告已变化 " + rid,
                    )


def load(folder, sampler=None):
    e = Engine.restore(read(folder / "state.json"), sampler=sampler)
    _validate_models(folder, e.pool)
    if e.state["status"] == "DELIVERED":
        for row in e.state["accepted"]:
            path = folder / "accepted" / f"{row['candidate_id']}-v{row['version']}.ldr"
            require(
                path.read_bytes() == e.pool.current(row["candidate_id"])["ldr"].encode("utf-8"),
                "交付副本已变化 " + path.name,
            )
    return e


def save(folder, engine):
    """Model paths are derived from verified pool coordinates, never from user reports."""
    snapshot = engine.snapshot()
    result = engine.result()
    for car in engine.pool.candidates.values():
        for entry in car["versions"].values():
            path = folder / entry["model_path"]
            _write(path, entry["ldr"])
            if entry["sequence"]:
                _write(path.with_suffix(".path"), entry["sequence"])
            if entry["local"]:
                _json(path.parent / "stage-one.json", entry["local"]["report"])
            for rid, row in entry["requests"].items():
                _json(folder / "requests" / f"{rid}.json", row["request"])
                if row["report"] is not None:
                    _json(folder / "reports" / f"{rid}.json", row["report"])
    for car in result["accepted"]:
        cid, v = car["candidate_id"], car["version"]
        _write(folder / "accepted" / f"{cid}-v{v}.ldr", engine.pool.current(cid)["ldr"])
    _json(folder / "pool.json", snapshot["pool"])
    write_summary(folder, result)
    _json(folder / "state.json", snapshot)


def write_summary(folder, result):
    """Regenerate presentation files without rewriting the model, budget or raw reports."""
    from .summary import markdown

    views = {}
    for rid in result["reports"]:
        # Only link local paths derived from validated request ids, never incoming evidence URLs.
        base = (
            Path("reports") / f"{rid}.views"
            if result["preferences"] is not None
            else Path("verifier") / rid / "report.views"
        )
        images = [base / f"{name}.png" for name in ("xp_zp", "xm_zp", "xm_zm", "xp_zm")]
        views[rid] = [p.as_posix() for p in images if (folder / p).is_file()]
    _json(folder / "decision.json", result)
    _write(folder / "README.md", markdown(result, views=views))
