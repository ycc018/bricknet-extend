"""Opt-in axle conversion. Keep the body and run a new, independent verification task."""

from collections import Counter
from math import isfinite

from assembly.axles import ACROSS, I, Layout, TREAD_ANGLE, axles as _axles, line
from decision.contract import require
from decision.policy import CLIP_REVIEW, PIN_REVIEW, refit_candidates
from pipeline.controller import Engine, Limits

# Only known matching holder, rim and tyre triples. Never mix rims across layouts.
LAYOUTS = {
    ("4600", "74967", "30028b"): Layout("3022", "3020", I),
    ("4600", "4624", "59895"): Layout("3022", "3020", I),
    ("2926", "6014b", "6015"): Layout("3710", "3031", ACROSS, ((3001, 24), (3020, 8))),
    ("6157", "93595", "50951"): Layout("3022", "3795", ACROSS, ((3020, 8), (3795, 8)), turn=True),
}


def _anchor(parts, stems, supports, remove, layout):
    def origin(i):
        xyz = tuple(map(float, parts[i][2:5]))
        require(all(isfinite(v) for v in xyz), "位置坐标无效")
        return xyz

    def orientation(i):
        return tuple(map(float, parts[i][5:14]))

    holders = sorted(origin(i) for i in supports)
    require(all(orientation(i) == (I if layout.turn else ACROSS) for i in supports), "轮架方向未适配")
    matches = []
    for i, part in enumerate(stems):
        if i in remove or part != layout.bed or orientation(i) != layout.bed_orientation:
            continue
        x, y, z = origin(i)
        if layout.turn:
            # 6157 has an offset plate. Its two supports flank the central 2x6 plate.
            if holders != [(x, y, z - 60), (x, y, z + 60)]:
                continue
        elif not all(hy == y - 8 and hz == z and abs(hx - x) <= 40 for hx, hy, hz in holders):
            continue
        matches.append(i)
    require(len(matches) == 1, "未找到唯一适配的底板与轮架位置")
    return matches[0], origin(matches[0])


PIN_LAYOUT = ("47720", "42610", "51011")
INTEGRATED_LAYOUT = ("2441", "4624", "87414")


def _special_layout(lines, parts, stems, triple, supports, remove):
    """Derive the replacement deck from known, uniquely located support geometry."""
    def position(i):
        return tuple(map(float, parts[i][2:5]))

    def orientation(i):
        return tuple(map(float, parts[i][5:14]))

    def anchors(stem, frame):
        return [i for i, s in enumerate(stems) if s == stem and orientation(i) == frame]

    removed = set(supports) | remove
    moved = []
    if triple == PIN_LAYOUT:
        require(sorted(supports.values()) == [2, 2] and
                all(orientation(i) == (0, 0, 1, 0, 1, 0, -1, 0, 0) for i in supports),
                "销轴车的轮架位置不匹配")
        holders = sorted(position(i) for i in supports)
        matches = []
        for i in anchors("3795", I):
            x, y, z = position(i)
            if holders == [(x-60, y+8, z), (x, y+8, z)] and any(
                    position(j) == (x+40, y+8, z) for j in anchors("3022", I)):
                matches.append(i)
        require(len(matches) == 1, "找不到与两只销轴支座匹配的底板")
        anchor = matches[0]
        x, y, z = position(anchor)
        extra = [line(3020, 0, x-20, y+8, z)]
        extra += _axles(x, y+16, z, Layout("", "", I), flat=True)
        replacement, height = "3020", 8
    else:
        require(list(supports.values()) == [4], "需要同一块四轮一体底板")
        anchor = next(iter(supports))
        require(orientation(anchor) == I, "需先按底板校正朝向")
        x, y, z = position(anchor)
        require(not any(s == "4079" for s in stems), "座椅已存在，不重复添加")
        # Move the matching rear stack one stud as a unit to clear the new seat.
        stack = [("3023b", -8, 40), ("3787", -24, 50), ("3023b", -8, 60)]
        for part, dy, dz in stack:
            matched = [i for i in anchors(part, I) if position(i) == (x, y+dy, z+dz)]
            require(len(matched) == 1, "一体底板后部支撑尚未适配")
            moved.append(matched[0])
        for i in moved:
            parts[i][4] = f"{position(i)[2] + 20:.12g}"
            lines[i] = " ".join(parts[i])
        extra = [line(4079, 0, x, y, z+10), line(3035, 0, x, y+8, z+10, ACROSS),
                 line(3022, 0, x, y, z-50), line(3022, 0, x, y, z+70)]
        extra += _axles(x, y+16, z+10, Layout("", "", I, ((3795, 8),)*3, turn=True), flat=True)
        replacement, height = "3035", 24
    kept = [value for i, value in enumerate(lines) if i not in removed]
    return "\n".join(kept + extra) + "\n", dict(
        holders=sorted(supports), replacement=replacement, removed=sorted(removed),
        anchor=anchor, spacer_ldu=height, added=len(extra), preserved=len(kept),
        wheel_phase_deg=TREAD_ANGLE, moved=moved,
    )


def _convert(model, *, flat=False):
    lines = [line for line in model["ldr"].splitlines() if line.split() and line.split()[0] != "0"]
    parts = [line.split() for line in lines]
    require(parts and all(len(p) == 15 and p[0] == "1" for p in parts), "需要平铺的 LDraw 装配")
    stems = [p[-1].lower().removesuffix(".dat") for p in parts]
    retention = next(x for x in model["report"]["results"] if x["check"] == "retention")
    supports = Counter()
    remove = set()
    layouts = set()

    def single(row, key):
        ids = row.get(key)
        require(isinstance(ids, list) and len(ids) == 1, "轮位与零件未一一对应")
        i = ids[0]
        require(type(i) is int and 0 <= i < len(parts), "轮组零件编号无效")
        return i

    for detail in retention["evidence"]:
        pin = detail.get("code") == PIN_REVIEW
        require(
            detail.get("code") in (CLIP_REVIEW, PIN_REVIEW)
            and detail.get("status") == "UNKNOWN"
            and detail.get("module") == ("single_axle" if pin else "wheel_clip")
            and detail.get("support_ids" if pin else "shaft_ids") == [],
            "仅支持四个独立卡扣轮或四个销轴轮",
        )
        holder, rim, tyre = (single(detail, k) for k in
                             ("shaft_ids" if pin else "support_ids", "wheel_ids", "tyre_ids"))
        triple = stems[holder], stems[rim], stems[tyre]
        require((triple == PIN_LAYOUT) if pin else (triple in LAYOUTS or triple == INTEGRATED_LAYOUT),
                "轮架与轮胎组合未适配")
        layouts.add(triple)
        supports[holder] += 1
        remove.update((rim, tyre))
    require(len(layouts) == 1 and len(remove) == 8 and len(retention["evidence"]) == 4,
            "需要同型轮架和四对独立轮胎轮毂")
    triple = layouts.pop()
    if triple in (PIN_LAYOUT, INTEGRATED_LAYOUT):
        return _special_layout(lines, parts, stems, triple, supports, remove)
    require(sorted(supports.values()) == [2, 2], "需要两个同型轮架")
    layout = LAYOUTS[triple]
    anchor, (x, y, z) = _anchor(parts, stems, supports, remove, layout)
    for i in supports:
        if layout.turn:
            parts[i][3] = f"{y+8:.15g}"
        lines[i] = " ".join(parts[i][:-1] + [layout.plate + ".dat"])
    kept = [line for i, line in enumerate(lines) if i not in remove]
    result = kept + _axles(x, y + 8, z, layout, flat=flat)
    changes = dict(
        holders=sorted(supports),
        replacement=layout.plate,
        removed=sorted(remove),
        anchor=anchor,
        spacer_ldu=sum(h for _, h in layout.spacers),
        added=len(result) - len(kept),
        preserved=len(kept) - len(supports),
        wheel_phase_deg=TREAD_ANGLE if flat else 0,
    )
    return "\n".join(result) + "\n", changes


def build(source, task):
    """Generate proposals only. Use drive() for their own requests, reports and selection."""
    previous = source.result()
    require(
        previous["status"] == "STOPPED" and not previous["accepted"] and not previous["requests"],
        "双轴改装仅适用于没有合格车且已停止的任务",
    )
    limits = source.limits
    require(
        not (limits.keep_tyres or limits.protected or limits.min_studs or limits.removable),
        "当前任务有保留或编辑限制，不能更换轮组",
    )
    candidates = list(refit_candidates(previous["candidates"], source.pool))
    require(candidates, "没有仅缺卡扣或销轴防脱证据的候选")
    target = Engine(
        task,
        previous["prompt"],
        preferences=previous["preferences"],
        limits=Limits(external_first=True, trials=0, target=limits.target),
    )
    refits = target.state["axle_refits"] = []
    for row in candidates:
        cid = row["candidate_id"]
        model = source.pool.current(cid)
        try:
            text, changes = _convert(model)
        except ValueError as exc:
            target.state["invalid"].append(dict(source=cid, reason=str(exc)))
            continue
        dest, _ = target.add(row["request_id"], text)
        refits.append(
            dict(
                source_candidate=cid,
                source_version=row["version"],
                source_request=row["request_id"],
                source_sha256=model["sha256"],
                candidate_id=dest,
                **changes,
            )
        )
    require(refits, "未找到适配的底板、轮架和轮组组合，原始模型保持不变")
    return target
