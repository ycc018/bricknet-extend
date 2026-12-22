"""Execute the pending verifier work in this process, without manual report transfers."""

from copy import deepcopy
from pathlib import Path
from time import monotonic

from decision.contract import _results, read, require
from pipeline.display import present
from pipeline.files import _json, save


def _verify(folder, engine, q):
    from verifier.contract import verify_request

    rid = q["request_id"]
    source = folder / "requests" / f"{rid}.json"
    require(read(source) == q, "待检请求已改变")
    model = engine.pool.current(q["candidate_id"])
    expected = (folder / model["model_path"]).resolve()
    require(model["request"] == q and expected.is_relative_to(folder.resolve()), "请求不属于当前模型")
    require(expected.read_bytes() == model["ldr"].encode("utf-8"), "待检模型已改变")
    legacy = q["schema_version"] == "0.2"
    if legacy:
        # Old task files use a run-relative model_path. Keep them byte-for-byte intact.
        source = folder / "verifier" / rid / "request.json"
        native = dict(deepcopy(q), schema_version="0.1", model_path="../../" + model["model_path"])
        _json(source, native)
        dest = source.with_name("report.json")
    else:
        native = q
        dest = folder / "reports" / source.name
    require((source.parent / native["model_path"]).resolve() == expected, "请求引用了其他模型")
    report = verify_request(source, views_dir=dest.with_suffix(".views"))
    if not legacy:
        return report
    _, rows = _results(native, report)
    _json(dest, report)
    converted = deepcopy(rows)
    for row in converted:
        for item in row["evidence"]:
            if "image" in item:
                item["image"] = f"../verifier/{rid}/" + item["image"]
    return {k: q[k] for k in ("schema_version", "candidate_id", "request_id", "version")} | {
        "results": converted
    }


def drive(engine, folder, *, renderer=None):
    """Persist each pending batch first. A failed invocation leaves its request resumable."""
    folder = Path(folder)
    if engine.state["status"] == "DELIVERED" and (folder / "state.json").is_file():
        return present(folder, engine, renderer=renderer)
    while True:
        # Resume the original batch before scheduling. An early positive must not
        # hide another candidate that was waiting when the previous run stopped.
        result = engine.result()
        if result["status"] != "WAITING" or not result["requests"] or engine.expired():
            result = engine.run(checkpoint=lambda current: save(folder, current))
        save(folder, engine)
        if result["status"] != "WAITING":
            return present(folder, engine, renderer=renderer)
        require(result["requests"], "等待状态没有有效请求")
        for index, q in enumerate(result["requests"], start=1):
            if engine.expired():
                break
            started = monotonic()
            try:
                report = _verify(folder, engine, q)
                require(engine.receive(report), "验证器回报与本次请求不匹配")
            finally:
                engine.used["seconds"] += monotonic() - started
            if index == len(result["requests"]):
                engine.state.update(status="ACTIVE", reason="BATCH_VERIFIED")
            # Never lose a completed report to an interrupted search or model call.
            save(folder, engine)
