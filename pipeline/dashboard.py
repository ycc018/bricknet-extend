"""Generate a self-contained offline review page without modifying verification evidence."""

from base64 import b64encode
from collections import defaultdict
import csv
from io import StringIO
import json
from pathlib import Path
from re import fullmatch
from math import isfinite

from decision.catalog import ACTIONS
from decision.contract import REQUIRED, require, read
from requirements_parser.details import inspect_details
from .display import _exclusive, _finals, _selected, _valid_outputs
from .files import _write, _write_bytes, load
from .geometry import vehicle_geometry
from .summary import CHECKS, REASONS, next_step, selected_cost

MAX_EMBED = 32 * 1024 * 1024


def _physics(report):
    results = {r["check"]: r["evidence"] for r in report["results"] if r.get("evidence")}
    roll = results.get("straight_roll", [])
    ground = results.get("ground_contact", [])
    static = results.get("stability", [{}])[0]
    summary = roll[0] if roll else {}

    def numbers(rows, key):
        return [x[key] for x in rows if type(x.get(key)) in (float, int) and isfinite(x[key])]

    facts = {
        "distance": summary.get("distance_ldu"),
        "duration": summary.get("elapsed_s"),
        "drift": summary.get("max_lateral_ldu"),
        "yaw": summary.get("max_yaw_deg"),
        "slip": max(numbers(roll, "slip_ratio"), default=None),
        "margin": static.get("support_margin_ldu"),
        "tilt": static.get("tilt_deg"),
        "clearance": min(numbers(ground, "clearance_ldu"), default=None),
    }
    facts = {k: v for k, v in facts.items() if type(v) in (float, int) and isfinite(v)}
    if summary.get("assumed_retained_axes"):
        facts["conditional"] = True
    motion = summary.get("trajectory")
    return facts, motion if type(motion) is dict else None


def _groups(report, part_count):
    """Connect verdicts to exact zero-based instances. Never infer an axle by proximity."""
    rows = {r["check"]: [e for e in r.get("evidence", []) if isinstance(e, dict)] for r in report["results"]}

    def indices(values):
        if isinstance(values, list) and all(type(i) is int and 0 <= i < part_count for i in values):
            return list(dict.fromkeys(values))
        return []

    def value(row, field):
        x = row.get(field)
        return x if type(x) in (int, float) and isfinite(x) else None

    groups = []
    for row in rows.get("static_collision", []):
        pair = indices(row.get("part_ids"))
        if len(pair) == 2:
            groups.append(
                dict(
                    kind="collision",
                    parts=pair,
                    depth=value(row, "penetration_ldu"),
                    tolerance=value(row, "tolerance_ldu"),
                )
            )
    for row in rows.get("rotation", []):
        axis = row.get("target_id")
        if not isinstance(axis, str) or not axis:
            continue
        wheels = indices(row.get("wheel_ids"))
        tyres = indices(row.get("tyre_ids"))
        supports = indices(row.get("support_ids"))
        shafts = indices(row.get("shaft_ids"))
        if not wheels:
            continue
        retention = next((r for r in rows.get("retention", []) if r.get("target_id") == axis), {})
        sweep = next((r for r in rows.get("sweep", []) if r.get("target_id") == axis), {})
        parts = sorted(set(wheels + tyres + supports + shafts))
        groups.append(
            dict(
                kind="axis",
                parts=parts,
                wheels=wheels,
                tyres=tyres,
                shafts=shafts,
                supports=supports,
                target=axis,
                rotation=row.get("status"),
                retention=retention.get("status"),
                play_ldu=value(retention, "axial_play_ldu"),
                sweep=sweep.get("status"),
                samples=value(sweep, "samples"),
                degrees=value(sweep, "sampled_range_deg"),
            )
        )
    return groups


def _visual(report):
    """Never assign the vehicle's aggregate score to an unmeasured view."""
    values = defaultdict(dict)
    for row in report["results"]:
        if row["check"] not in ("appearance", "body_color"):
            continue
        evidence = row.get("evidence") or []
        if not evidence or type(evidence[0]) is not dict:
            continue
        header = evidence[0]
        for item in evidence[1:]:
            if not isinstance(item, dict) or item.get("view") not in ("xp_zp", "xp_zm", "xm_zp", "xm_zm"):
                continue
            name = item["view"]
            if row["check"] == "appearance":
                for key, val in (("threshold", header.get("min_score")), ("score", item.get("score"))):
                    if type(val) in (float, int) and 0 <= val <= 1:
                        values[name][key] = val
            else:
                count, colors = item.get("body_pixels"), item.get("color_pixels")
                target = header.get("expected")
                if type(count) is int and count > 0 and isinstance(colors, dict) and isinstance(target, str):
                    pixels = colors.get(target, 0)
                    if type(pixels) is int and 0 <= pixels <= count:
                        values[name]["share"] = pixels / count
    return dict(values)


def _bill(bill):
    buf = StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["零件型号", "LDraw 颜色编号", "数量", "实例编号"])
    for item in bill:
        # No arbitrary formulas, leading tabs, or user-supplied names in spreadsheet cells.
        if not fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]*", item["part"]) or not fullmatch(
            r"[0-9]+", item["color"]
        ):
            return None
        writer.writerow([item["part"], item["color"], item["count"], " ".join(map(str, item["ids"]))])
    return "\ufeff" + buf.getvalue()


def _assets(folder, row):
    rid = row["request_id"]
    if not rid or not fullmatch(r"[A-Za-z0-9_-]+", rid):
        return []
    for relative in (f"reports/{rid}.views", f"verifier/{rid}/report.views"):
        files = [f"{relative}/{side}.png" for side in ("xp_zp", "xm_zp", "xm_zm", "xp_zm")]
        found = [
            name
            for name in files
            if (folder / name).is_file() and (folder / name).resolve().is_relative_to(folder)
        ]
        if found:
            return found
    return []


def _display(folder, engine, accepted):
    manifest = folder / "display.json"
    ready = {}
    if not manifest.is_file():
        return ready
    try:
        records = read(manifest).get("items", [])
        for winner in accepted:
            spec = dict(_selected(folder, engine, winner), quality="high")
            for record in records:
                if (
                    record.get("status") == "READY"
                    and all(record.get(k) == v for k, v in spec.items())
                    and _valid_outputs(folder, record)
                ):
                    ready[winner["request_id"]] = {
                        k: record[k] for k in ("image_path", "scene_path") if record.get(k)
                    }
                    break
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        # Never use stale renderer paths, even when the page is rebuilt offline.
        pass
    return ready


def _matched_archive(result, row, source):
    """An imported filename is only a hint. Check the exact draw, prompt and assembly."""
    names = result.get("input_files")
    if not isinstance(names, list) or len(names) != 1 or row["cid"] != "C01" or row["version"] != 1:
        return None
    try:
        from experiments.selected import CASES, filename, restore

        key = next((k for k in CASES if names[0] == filename(k)), None)
        if key is None:
            return None
        draw = restore(key)
        if result.get("prompt") != draw["prompt"] or source != draw["ldr"]:
            return None
        return draw
    except (ImportError, ValueError, KeyError, OSError, RuntimeError, IndexError, TypeError, AttributeError):
        # Missing optional archives or meshes must not prevent reviewing a saved report.
        return None


def _origin_groups(result, row, source):
    """Explain only the original ordered assembly emitted by the two constrained generators."""
    mode = (result.get("generator") or {}).get("name")
    if mode is None:
        saved = _matched_archive(result, row, source)
        if not saved:
            return None
        groups = _group_draw(saved, "guided", row, source)
        return groups | {"archive": saved["archive"], "title": saved["title"]} if groups else None
    if mode not in ("hybrid", "guided") or row["version"] != 1:
        return None
    matching = [g for g in result.get("generations", [])
                if g.get("child_id") == row["cid"] and g.get("version") == row["version"]
                and g.get("format") == "ldr" and g.get("action") in ("GENERATE", "RESAMPLE")]
    if len(matching) != 1:
        return None
    return _group_draw(matching[0], mode, row, source)


def _group_draw(draw, mode, row, source):
    from generators.builder import Vehicle

    try:
        design = draw["design"]
        fixed, count, total = design.get("fixed", 0), design["attached"], design["proposed"]
        steps = draw["body"]["placed"]
        if not (
            all(type(i) is int for i in (fixed, count, total))
            and fixed >= 0 and (fixed > 0) == (mode == "guided")
            and 4 <= count <= total and isinstance(steps, list) and len(steps) == count
            and all(type(i) is int and fixed < i <= fixed + total for i in steps)
            and steps == sorted(set(steps))
        ):
            return None
        vehicle = Vehicle(design["kind"], design["color"], draw["seed"])
        vehicle.deck()
    except (KeyError, ValueError, AttributeError, TypeError):
        return None
    lines = [line for line in source.splitlines() if line.strip()]
    deck = len(vehicle.parts)
    if lines[:deck] != vehicle.parts or len(lines) != row["parts"] or deck + fixed + count != len(lines):
        return None
    return dict(base=list(range(deck)), fixture=list(range(deck, deck + fixed)),
                neural=list(range(deck + fixed, len(lines))), proposed=total, steps=steps)


def _record(folder, model, result, cid, active):
    rid, v = model["active_request_id"], model["version"]
    source = model["ldr"]
    request = model["requests"].get(rid) or {}
    full = request.get("report") is not None
    checks = result["reports"].get(rid, {}) if full else {}
    diagnosis = result["diagnoses"].get(rid, [])
    issues = [x for x in checks.values() if x["status"] == "FAIL"]
    edits = [op for op in result.get("edits", []) if op["candidate_id"] == cid and op["version"] == v]
    action = (
        ACTIONS.get(edits[-1]["action"], "装配修改")
        if edits
        else {"ORIGINAL": "原始候选", "ROLLBACK": "回滚续写", "LOCAL_REPAIR": "局部试装"}.get(
            model["action"], "候选"
        )
    )
    parts = [line.split() for line in source.splitlines() if line.split() and line.split()[0] == "1"]
    bill = defaultdict(list)
    for index, p in enumerate(parts):
        if len(p) == 15:
            bill[(p[-1].removesuffix(".dat"), p[1])].append(index)
    score = sum(checks.get(key, {}).get("status") == "PASS" for key in REQUIRED)
    state = request.get("classification") or (model.get("local") or {}).get("classification") or {}
    row = dict(
        cid=cid,
        version=v,
        parent=model["parent_version"],
        request_id=rid,
        action=action,
        current=active,
        ldr=f"{cid}/v{v}/model.ldr",
        checks=checks,
        diagnoses=diagnosis,
        outcome=state.get("outcome"),
        failed=state.get("failed", []),
        full=full,
        passed=score,
        parts=len(parts),
        details=inspect_details(result.get("prompt"), source),
        faults=len(issues),
        bill=[dict(part=p, color=c, count=len(ids), ids=ids) for (p, c), ids in sorted(bill.items())],
        groups=_groups(request["report"], len(parts)) if full else [],
    )
    if full and fullmatch(r"[a-zA-Z0-9_-]+", rid):
        row.update(report=f"reports/{rid}.json", views=_assets(folder, row))
        row["visual"] = _visual(request["report"])
        row["physics"], row["_motion"] = _physics(request["report"])
    return row


def _page(folder, engine):
    from decision.policy import refit_candidates

    result = engine.result()
    limits = engine.limits
    refittable = ()
    if (result["status"] == "STOPPED" and not result["accepted"] and not result["requests"]
            and not (limits.keep_tyres or limits.protected or limits.min_studs or limits.removable)):
        refittable = tuple(r["candidate_id"] for r in refit_candidates(result["candidates"], engine.pool))
    winners = _finals(engine)
    ready = _display(folder, engine, winners)
    chosen = {(r["candidate_id"], r["version"]) for r in winners}
    models = []
    for cid, car in engine.pool.candidates.items():
        for model in car["versions"].values():
            current = model["version"] == car["current_version"]
            if not current and not model["active_request_id"]:
                continue
            row = _record(folder, model, result, cid, current)
            origin = _origin_groups(result, row, model["ldr"])
            if origin:
                row["origin"] = origin
            row["accepted"] = (cid, row["version"]) in chosen
            if row["accepted"]:
                row["ldr"] = f"accepted/{cid}-v{row['version']}.ldr"
                row.update(ready.get(row["request_id"], {}))
                contents = _bill(row["bill"])
                if contents and sum(item["count"] for item in row["bill"]) == row["parts"]:
                    billfile = f"accepted/{cid}-v{row['version']}-parts.csv"
                    require((folder / billfile).resolve().is_relative_to(folder), "清单路径超出任务目录")
                    _write(folder / billfile, contents)
                    row["parts_csv"] = billfile
            models.append((row, model["ldr"]))
    # Load the selected model first, then other current versions. Bound memory on large batches.
    remaining = MAX_EMBED
    for row, text in sorted(models, key=lambda pair: (not pair[0]["accepted"], not pair[0]["current"])):
        motion = row.pop("_motion", None)
        if remaining <= 0 and not row["accepted"]:
            continue
        try:
            glb = vehicle_geometry(text)
        except (ImportError, ValueError, RuntimeError, OSError, KeyError, IndexError, TypeError):
            continue
        if row["accepted"]:
            path = Path(row["ldr"]).with_suffix(".glb")
            require((folder / path).resolve().is_relative_to(folder), "导出路径超出任务目录")
            _write_bytes(folder / path, glb)
            row["glb"] = path.as_posix()
        if motion:
            try:
                animated = vehicle_geometry(text, motion=motion)
            except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
                # Legacy or unverifiable trajectory data should not hide the static model.
                pass
            else:
                if row["accepted"]:
                    moving = path.with_name(path.stem + "-roll.glb")
                    require((folder / moving).resolve().is_relative_to(folder), "推行导出路径无效")
                    _write_bytes(folder / moving, animated)
                    row["roll_glb"] = moving.as_posix()
                if len(animated) <= remaining:
                    glb = animated
                    row["playable"] = True
        if len(glb) <= remaining:
            row["data"] = b64encode(glb).decode("ascii")
            remaining -= len(glb)
    name = result.get("generator", {}).get("name")
    origin = {"builder": "结构化生成", "bricknet": "BrickNet 自由生成", "hybrid": "混合生成 · BrickNet 车身",
              "guided": "预装部件 · BrickNet 续写"}.get(
        name, name or ("双轴改装" if result.get("axle_refits") else "文件复验")
    )
    if len(models) == 1 and (archive := models[0][0].get("origin", {}).get("archive")):
        origin = "归档复验 · " + archive.split(" · ")[0]
    trace = [
        dict(
            seed=g["seed"],
            action=g["action"],
            tokens=g.get("tokens"),
            estimated=selected_cost(g["plan"]),
            error=g.get("error"),
            cid=g.get("child_id"),
            version=g.get("version"),
            design=g.get("design"),
            visual_retry=g.get("visual_retry", False),
            estimates=g["plan"].get("estimates", []),
            keep=g["plan"].get("keep"),
        )
        for g in result["generations"]
    ]
    pages = [
        f"compare-{cid}.html"
        for cid in engine.pool.candidates
        if (folder / f"compare-{cid}.html").is_file()
        and (folder / f"compare-{cid}.html").resolve().is_relative_to(folder)
    ]
    data = dict(
        prompt=result["prompt"],
        status=result["status"],
        reason=REASONS.get(result["reason"], "处理中"),
        source=origin,
        models=[r for r, _ in models],
        usage=result["used"],
        trace=trace,
        pages=pages,
        checks=CHECKS,
        required=REQUIRED,
        accepted=len(winners),
        requested=result["limits"]["target"],
        preferences=result["preferences"],
        count=len(engine.pool.candidates),
        error=result.get("generator_error"),
        advice=next_step(result, refittable=refittable),
    )
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    page = folder / "index.html"
    require(page.resolve().is_relative_to(folder), "结果页路径无效")
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    _write(page, template.replace("__RESULTS__", payload))
    return page


def publish(folder):
    """Validate the task before embedding any geometry or linking to Blender output."""
    folder = Path(folder).resolve()
    with _exclusive(folder):
        return _page(folder, load(folder))
