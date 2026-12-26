"""Final presentation is a sidecar. Never dispatch work during scoring or candidate search."""

import os
import re
import subprocess
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

from decision import policy
from decision.contract import read, report_diagnosis, require

from .files import _json, load, write_summary
from .renderers import Renderer, prepare_device


def _finals(engine):
    result = engine.result()
    if result["status"] != "DELIVERED":
        return []
    winners = policy.select(result["candidates"], engine.limits.target)
    require(
        result["reason"] == "TARGET_REACHED"
        and not result["requests"]
        and len(winners) == engine.limits.target
        and winners == result["accepted"],
        "最终版本尚未选定或已变化",
    )
    return winners


def _selected(folder, engine, row):
    """Resolve the verifier's actual input, including older run-relative requests."""
    cid, version, rid = (row[k] for k in ("candidate_id", "version", "request_id"))
    model = engine.pool.current(cid)
    source = folder / "requests" / f"{rid}.json"
    report = folder / "reports" / source.name
    q, r = read(source), read(report)
    require(q == model["request"] and r == model["report"], "已保存的请求或报告与最终版本不一致")
    diagnosis = report_diagnosis(q, r)
    require(diagnosis["classification"]["outcome"] == "ELIGIBLE", "必检没有全部通过")
    base = source.parent if q["schema_version"] == "0.1" else folder
    path = (base / q["model_path"]).resolve()
    copy = folder / "accepted" / f"{cid}-v{version}.ldr"
    require(
        path == (folder / row["model_path"]).resolve()
        and path.is_relative_to(folder)
        and copy.resolve().is_relative_to(folder)
        and path.read_bytes() == copy.read_bytes() == model["ldr"].encode("utf-8"),
        "选定版本和交付文件不一致",
    )
    return {
        "request_id": rid,
        "candidate_id": cid,
        "version": version,
        "model_path": row["model_path"],
        "model_sha256": model["sha256"],
    }


VIEW_NAMES = ("perspective", "front", "rear", "left", "right", "top")


@contextmanager
def _exclusive(folder):
    """Cross-process non-blocking lock. Closing the handle also releases it on a crash."""
    with (folder / ".display.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("这个任务正在渲染，请等本次出图完成") from exc
        yield


def _name(renderer):
    return getattr(renderer, "name", None) or getattr(renderer, "__name__", type(renderer).__name__)


def _sha(path):
    h = sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _intact(folder, key, digest):
    path = folder / key
    return path.resolve() == path and path.is_file() and _sha(path) == digest


def _valid_outputs(folder, row):
    """Never copy unchecked image, view or scene paths from a sidecar to the result page."""
    path = row.get("image_path")
    standard = row["quality"] == "standard"
    prefix = (
        f"previews/{row['candidate_id']}-v{row['version']}/standard-"
        if standard
        else f"display/{row['request_id']}/high-"
    )
    if (
        not isinstance(path, str)
        or not re.fullmatch(rf"{re.escape(prefix)}[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\.png", path)
        or row.get("job") != path.rsplit("/", 1)[0]
        or any(type(row.get(k)) is not int or row[k] <= 0 for k in ("width", "height"))
        or not _intact(folder, path, row.get("image_sha256"))
    ):
        return False
    job = row["job"]
    if "scene_path" in row or (row.get("renderer") == "renderer" and "views" in row):
        scene = f"{job}/model.blend"
        if row.get("scene_path") != scene or not _intact(folder, scene, row.get("scene_sha256")):
            return False
    if "view_paths" in row or row.get("views") == "all":
        paths = {name: f"{job}/{name}.png" for name in VIEW_NAMES}
        hashes = row.get("view_sha256")
        if row.get("view_paths") != paths or path != paths["perspective"] or not isinstance(hashes, dict):
            return False
        if any(not _intact(folder, paths[k], hashes.get(k)) for k in VIEW_NAMES[1:]):
            return False
    record = folder / job / ("preview.json" if standard else "render.json")
    if (standard or record.exists()) and (record.resolve() != record or read(record) != row):
        return False
    return True


def _cached(folder, spec, records):
    for row in records:
        if not isinstance(row, dict) or any(row.get(k) != v for k, v in spec.items()):
            continue
        if row.get("status") == "READY":
            if _valid_outputs(folder, row):
                return row
            return dict(spec, status="FAILED", image_path=None, error="原图、场景或记录不完整，请单独重试")
        if row.get("status") in ("FAILED", "PENDING", "RUNNING") and row.get("image_path") is None:
            return {k: v for k, v in row.items() if k not in ("scene_path", "view_paths")}
    return dict(spec, status="PENDING", image_path=None)


def _image_size(image):
    from PIL import Image

    require(
        image.is_file() and image.resolve() == image and image.stat().st_size > 0,
        f"渲染器没有生成有效的 {image.name}",
    )
    with Image.open(image) as picture:
        require(picture.format == "PNG", "渲染输出须为 PNG")
        picture.verify()
    with Image.open(image) as picture:
        picture.load()
        return picture.size


def _render(folder, item, renderer):
    directory = (
        folder / "display" / item["request_id"]
        if item["quality"] == "high"
        else folder / "previews" / f"{item['candidate_id']}-v{item['version']}"
    )
    require(directory.resolve().is_relative_to(folder), "展示目录越界")
    directory.mkdir(exist_ok=True, parents=True)
    job = Path(mkdtemp(prefix=item["quality"] + "-", dir=directory))
    item["job"] = job.relative_to(folder).as_posix()
    # An isolated copy prevents the renderer from rewriting the accepted model.
    model = job / "model.ldr"
    source = (folder / item["model_path"]).read_bytes()
    require(sha256(source).hexdigest() == item["model_sha256"], "模型内容已变化")
    model.write_bytes(source)
    image = Path(renderer(model, job, item["quality"]))
    require(image.parent == job and re.fullmatch(r"[a-zA-Z0-9_-]+\.png", image.name), "图片不在本次目录")
    require(model.read_bytes() == source, "渲染器改写了输入装配")
    scene = job / "model.blend"
    builtin = isinstance(renderer, Renderer) and renderer.name == "renderer"
    if builtin or scene.exists():
        require(
            scene.resolve() == scene and scene.is_file() and scene.stat().st_size > 0,
            "缺少有效的 model.blend",
        )
    width, height = _image_size(image)
    if builtin:
        from renderer.__main__ import QUALITY

        expected = QUALITY[item["quality"]][:2]
        require((width, height) == expected, f"主图尺寸不符，应为 {expected[0]} × {expected[1]}")
    ready = dict(
        status="READY",
        image_path=image.relative_to(folder).as_posix(),
        width=width,
        height=height,
        image_sha256=_sha(image),
    )
    if getattr(renderer, "views", None) == "all":
        paths = {name: job / f"{name}.png" for name in VIEW_NAMES}
        require(image == paths["perspective"], "六视图必须包含透视主图")
        for name in VIEW_NAMES[1:]:
            require(_image_size(paths[name]) == (width, height), f"视图 {name} 尺寸不符")
        ready["view_paths"] = {k: p.relative_to(folder).as_posix() for k, p in paths.items()}
        ready["view_sha256"] = {k: _sha(paths[k]) for k in VIEW_NAMES[1:]}
    if scene.is_file():
        ready.update(scene_path=scene.relative_to(folder).as_posix(), scene_sha256=_sha(scene))
    return ready


def _attempt(folder, item, renderer, *, validate=None):
    try:
        if isinstance(renderer, Renderer):
            item.update(views=renderer.views, background=renderer.background, device=renderer.device)
        ready = _render(folder, item, renderer)
        if validate is not None:
            validate()
        item.update(ready)
    except Exception as exc:
        # Do not propagate post-processing errors back into the search loop.
        item["status"] = "FAILED"
        if isinstance(exc, subprocess.CalledProcessError):
            item.update(error=f"渲染进程退出码 {exc.returncode}", exit_code=exc.returncode)
        elif isinstance(exc, subprocess.TimeoutExpired):
            item["error"] = f"TimeoutExpired: 渲染超过 {exc.timeout} 秒"
        else:
            item["error"] = f"{type(exc).__name__}: {exc}"
        if item.get("job"):
            log = folder / item["job"] / "stderr.log"
            with suppress(OSError):
                if not log.is_file() or log.is_symlink():
                    return
                with log.open("rb") as stream:
                    stream.seek(max(0, log.stat().st_size - 16000))
                    item["stderr"] = stream.read().decode("utf-8", "replace")[-4000:]


def preview(folder, engine, candidate, *, renderer, version=None):
    """On-demand standard image. Does not write selection, search, evidence or HD files."""
    folder = Path(folder).resolve()
    require(candidate in engine.pool.candidates, "未知候选")
    if version is None:
        version = engine.pool.current(candidate)["version"]
    model = engine.pool.candidates[candidate]["versions"].get(str(version))
    require(model is not None, "未知候选版本")
    item = dict(
        candidate_id=candidate,
        version=version,
        model_path=model["model_path"],
        model_sha256=model["sha256"],
        request_id=model["active_request_id"],
        quality="standard",
        status="RUNNING",
        image_path=None,
        renderer=_name(renderer),
    )
    _attempt(folder, item, renderer)
    if item.get("job"):
        _json(folder / item["job"] / "preview.json", item)
    return item


def _review_pick(result):
    if (
        result["status"] == "STOPPED"
        and not result["accepted"]
        and not result["requests"]
        and result["review_candidates"]
    ):
        return result["review_candidates"][0]
    return None


def _previous_preview(folder, row, digest, renderer):
    """Only reuse a standard preview bound to this request, version and geometry."""
    directory = folder / "previews" / f"{row['candidate_id']}-v{row['version']}"
    require(directory.resolve() == directory, "预览目录已变化")
    expected = {k: row[k] for k in ("candidate_id", "version", "model_path", "request_id")}
    expected.update(quality="standard", model_sha256=digest)
    if renderer is not None:
        expected["renderer"] = _name(renderer)
        if isinstance(renderer, Renderer):
            expected.update(views=renderer.views, background=renderer.background)
    for record in sorted(
        directory.glob("standard-*/preview.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True
    ):
        if record.resolve() != record:
            continue
        try:
            item = read(record)
            if not isinstance(item, dict) or any(item.get(k) != v for k, v in expected.items()):
                continue
            if item.get("job") != record.parent.relative_to(folder).as_posix():
                continue
            if item.get("status") == "READY":
                return item if _valid_outputs(folder, item) else None
            if renderer is None and item.get("status") == "FAILED" and item.get("image_path") is None:
                return item
        except (OSError, ValueError):
            continue
    return None


def _review_locked(folder, engine, result, renderer):
    """No state changes, accepted copy, or final-render manifest for a review candidate."""
    row = _review_pick(result)
    if not row:
        return result
    cid = row["candidate_id"]
    digest = engine.pool.current(cid)["sha256"]

    def validate():
        saved = load(folder)
        require(
            _review_pick(saved.result()) == row and saved.pool.current(cid)["sha256"] == digest,
            "待实物验证的模型或报告已变化，请重新查看本轮结果",
        )

    validate()
    item = _previous_preview(folder, row, digest, renderer)
    if item is None and renderer is not None:
        item = preview(folder, engine, cid, renderer=renderer, version=row["version"])
        validate()
    if item:
        result["review_preview"] = item
    write_summary(folder, result)
    return result


def present(folder, engine, *, renderer=None, retry=False, force=False):
    """Dispatch only after all checks. Standard review previews stay separate from final renders."""
    folder = Path(folder).resolve()
    winners = _finals(engine)
    if not winners:
        result = engine.result()
        if not _review_pick(result):
            return result
        prepare_device(engine, renderer)
        with _exclusive(folder):
            return _review_locked(folder, engine, result, renderer)
    prepare_device(engine, renderer)
    with _exclusive(folder):
        return _present_locked(folder, engine, winners, renderer, retry, force)


def link_comparisons(folder, engine, pages):
    """An independent render may have finished while the comparison pages were built."""
    folder = Path(folder).resolve()
    winners = _finals(engine)
    with _exclusive(folder):
        engine.state["comparisons"] = [p.name for p in pages]
        _json(folder / "state.json", engine.snapshot())
        if winners:
            return _present_locked(folder, engine, winners, None, False, False)
        result = engine.result()
        if _review_pick(result):
            return _review_locked(folder, engine, result, None)
        write_summary(folder, result)
        return result


def _present_locked(folder, engine, winners, renderer, retry, force):
    specs = [dict(_selected(folder, engine, row), quality="high") for row in winners]
    manifest = folder / "display.json"
    try:
        data = read(manifest) if manifest.is_file() else {"items": []}
        require(isinstance(data, dict) and isinstance(data.get("items"), list), "渲染记录格式无效")
        items = [_cached(folder, spec, data["items"]) for spec in specs]
    except (ValueError, OSError) as exc:
        items = [
            dict(spec, status="FAILED", image_path=None, error=f"读取渲染记录失败，请单独重试。{exc}")
            for spec in specs
        ]
    result = engine.result()
    result["display"] = items

    def publish():
        _json(manifest, {"items": items})
        write_summary(folder, result)

    for i, item in enumerate(items):
        if renderer is None or (
            not force and (item["status"] == "READY" or (item["status"] != "PENDING" and not retry))
        ):
            continue
        # Drop the previous link before dispatch, including on an explicit re-render.
        items[i] = item = dict(specs[i], status="RUNNING", image_path=None, renderer=_name(renderer))
        publish()
        # A render can take minutes. Recheck the persisted input before linking the new file.
        _attempt(folder, item, renderer, validate=lambda row=winners[i]: _selected(folder, engine, row))
        if item.get("job"):
            _json(folder / item["job"] / "render.json", item)
    publish()
    return result
