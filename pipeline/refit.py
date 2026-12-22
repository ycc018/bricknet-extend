"""Opt-in axle conversion. Keep the body and run a new, independent verification task."""

from collections import Counter
from dataclasses import dataclass
from math import isfinite

from decision.contract import require
from decision.policy import CLIP_REVIEW
from pipeline.controller import Engine, Limits

I = (1, 0, 0, 0, 1, 0, 0, 0, 1)
ACROSS = (0, 0, -1, 0, 1, 0, 1, 0, 0)
FLIP = (-1, 0, 0, 0, 1, 0, 0, 0, -1)


@dataclass(frozen=True)
class Layout:
    plate: str
    bed: str
    bed_orientation: tuple
    spacers: tuple = ()  # (part, height in LDU), from the bed down.
    turn: bool = False


# Only known matching holder, rim and tyre triples. Never mix rims across layouts.
LAYOUTS = {
    ("4600", "74967", "30028b"): Layout("3022", "3020", I),
    ("4600", "4624", "59895"): Layout("3022", "3020", I),
    ("2926", "6014b", "6015"): Layout("3710", "3031", ACROSS, ((3001, 24), (3020, 8))),
    ("6157", "93595", "50951"): Layout("3022", "3795", ACROSS, ((3020, 8), (3795, 8)), turn=True),
}


def _axles(x, y, z, layout):
    """Place a pair of through axles below the anchor, following two-axles-tyres.ldr."""
    pieces = []

    def add(part, color, dx, dy, dz, rotation=I):
        if layout.turn:
            # Rotate both the offset and the part frame by 90 degrees about the vertical.
            dx, dz = -dz, dx
            rotation = tuple(-v for v in rotation[6:]) + rotation[3:6] + rotation[:3]
        matrix = " ".join(map(str, rotation))
        pieces.append(f"1 {color} {x+dx:.15g} {y+dy:.15g} {z+dz:.15g} {matrix} {part}.dat")

    for part, height in layout.spacers:
        add(part, 0 if layout.turn else 71, 0, 0, 0)
        y += height
    add(3795, 72, 0, 24, 0)
    for dx in (-40, 40):
        for dz in (-10, 10):
            add(3700, 72, dx, 0, dz)
        add(32073, 7, dx, 10, 0, ACROSS)
        add(3482, 71, dx, 10, -31, FLIP)
        add(3482, 71, dx, 10, 31)
    for dx in (-40, 40):
        add(3483, 0, dx, 10, -31, FLIP)
        add(3483, 0, dx, 10, 31)
    return pieces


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


def _convert(model):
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
        require(
            detail.get("code") == CLIP_REVIEW
            and detail.get("status") == "UNKNOWN"
            and detail.get("module") == "wheel_clip"
            and detail.get("shaft_ids") == [],
            "仅支持四个独立卡扣轮",
        )
        holder, rim, tyre = (single(detail, k) for k in ("support_ids", "wheel_ids", "tyre_ids"))
        triple = stems[holder], stems[rim], stems[tyre]
        require(triple in LAYOUTS, "轮架与轮胎组合未适配")
        layouts.add(triple)
        supports[holder] += 1
        remove.update((rim, tyre))
    require(
        len(layouts) == 1 and sorted(supports.values()) == [2, 2] and len(remove) == 8,
        "需要两个同型轮架和四对独立轮胎轮毂",
    )
    layout = LAYOUTS[layouts.pop()]
    anchor, (x, y, z) = _anchor(parts, stems, supports, remove, layout)
    for i in supports:
        if layout.turn:
            parts[i][3] = f"{y+8:.15g}"
        lines[i] = " ".join(parts[i][:-1] + [layout.plate + ".dat"])
    kept = [line for i, line in enumerate(lines) if i not in remove]
    result = kept + _axles(x, y + 8, z, layout)
    changes = dict(
        holders=sorted(supports),
        replacement=layout.plate,
        removed=sorted(remove),
        anchor=anchor,
        spacer_ldu=sum(h for _, h in layout.spacers),
        added=len(result) - len(kept),
        preserved=len(kept) - len(supports),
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
    require(previous["review_candidates"], "没有仅缺卡扣防脱证据的候选")
    target = Engine(
        task,
        previous["prompt"],
        preferences=previous["preferences"],
        limits=Limits(external_first=True, trials=0, target=limits.target),
    )
    refits = target.state["axle_refits"] = []
    for row in previous["review_candidates"]:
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
