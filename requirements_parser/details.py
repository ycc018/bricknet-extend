"""Optional evidence for explicitly mentioned parts, independent of the 13 mechanical checks.

A hit refers to a part number or a small relative placement pattern. Missing
evidence is inconclusive: people often build the same feature in other ways.
"""

from dataclasses import dataclass
import math
import re

from . import PALETTE, normalize_color

# Short allowlists intentionally exclude steering holders, bearings and printed graphics.
STEERING = {"3829c01", "16091", "2741", "2819", "30663", "41850", "874"}
WINDSCREENS = {
    "30841",
    "81911",
    "3823",
    "62360",
    "62576",
    "18973",
    "13760c01",
    "13760c02",
    "103918",
    "30161",
    "2437",
    "2483",
    "2620",
    "6567",
    "6070",
}
SPOILERS = {"30626", "30925", "61073", "98834"}
TRANS = {40, 41, 42, 43, 44, 45, 46, 47, 33, 34, 35, 36, 37, 38, 39, 57}
SEATS = {"4079"}
QUANTITIES = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "single": 1,
    "double": 2,
    "单": 1,
    "一": 1,
    "双": 2,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
}


@dataclass(frozen=True)
class Part:
    i: int
    stem: str
    color: int
    pos: tuple
    rot: tuple


def _parts(ldr):
    i = 0
    for line in ldr.splitlines():
        fields = line.split()
        if not fields or fields[0] != "1":
            continue
        i += 1
        if len(fields) != 15 or not fields[-1].lower().endswith(".dat"):
            continue
        try:
            xyz = tuple(map(float, fields[2:5]))
            mat = tuple(map(float, fields[5:14]))
            color = int(fields[1])
        except (ValueError, OverflowError):
            continue
        if all(math.isfinite(n) for n in xyz + mat):
            yield Part(i - 1, fields[-1][:-4].lower(), color, xyz, mat)


def _references(text):
    text = text.lower().replace("–", "-").replace("‑", "-")
    # Avoid inventing positive requirements from negative or alternative wording.
    if re.search(
        r"\b(?:without|no|not|except|avoid|either|or)\b|不要|没有|去掉|不带|不需要|无需|不含|或者|无(?:需|尾翼|座|方向盘|挡风玻璃)",
        text,
    ):
        return {}
    requested = {}
    if re.search(r"方向盘|\bsteering[- ]wheel\b", text):
        requested["steering"] = "方向盘"
    if re.search(r"\bseat(?:s|er)?\b|座(?:椅|位)|车座|[单双一两二三四1-4]座", text):
        requested["seat"] = "座位"
    if re.search(r"挡风(?:玻璃|窗|板)?|风挡|前窗|\bwind(?:screen|shield)s?\b", text):
        requested["screen"] = "挡风玻璃"
    if re.search(r"车顶|\broof\b", text):
        requested["roof"] = "车顶"
    if re.search(r"尾翼|后扰流板|\b(?:rear[- ]wing|(?:rear[- ])?spoiler)\b", text):
        requested["spoiler"] = "尾翼"
    if re.search(r"货斗|敞开式?车斗|开放式?车斗|\b(?:cargo|pickup|truck)[- ]bed\b", text):
        requested["bed"] = "货斗"
    if re.search(r"警灯|\blight[- ]?bar\b", text):
        requested["lightbar"] = "警灯"
    return requested


def roof_color(text):
    text = text.lower().replace("gray", "grey")
    m = re.search(r"\b(" + "|".join(PALETTE) + r")[- ]roof\b|([红蓝绿黄白黑灰橙])色?(?:的)?车顶", text)
    return normalize_color(m.group(1) or m.group(2)) if m else None


def seat_count(text):
    m = re.search(
        r"(?:\b(one|two|three|four|single|double|[0-9]{1,2})[- ]+seat(?:s|er)?\b|([单双一两二三四]|[0-9]{1,2})\s*个?座(?:椅|位)?)",
        text.lower(),
    )
    if m:
        qty = m.group(1) or m.group(2)
        return int(qty) if qty.isdigit() else QUANTITIES[qty]
    return None


def _layout(parts, pattern, *, open_bed=False):
    """Match relative placements at any translation and four horizontal orientations."""
    by_pos = {(p.stem, p.pos): p for p in parts}
    # The first part's long axis runs along Z in the reference orientation.
    for root in parts:
        if root.stem != pattern[0][0] or root.rot[4] != 1:
            continue
        for c, s in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            ids = []
            for stem, x, y, z, across, colors in pattern:
                loc = (root.pos[0] + c * x - s * z, root.pos[1] + y, root.pos[2] + s * x + c * z)
                p = by_pos.get((stem, loc))
                if p is None or p.rot[4] != 1 or (colors and p.color not in colors):
                    break
                if across is not None and abs(p.rot[0]) != (abs(s) if across else abs(c)):
                    break
                ids.append(p.i)
            else:
                if open_bed:
                    blocked = False
                    for p in parts:
                        dx, dz = p.pos[0] - root.pos[0], p.pos[2] - root.pos[2]
                        if (
                            0 < c * dx + s * dz < 100
                            and abs(-s * dx + c * dz) < 30
                            and p.pos[1] <= root.pos[1]
                        ):
                            blocked = True
                            break
                    if blocked:
                        continue
                return ids
    return []


def _feature(key, text, parts):
    if key == "roof":
        roof = roof_color(text)
        colors = {PALETTE[roof]} if roof else None
        group = _layout(
            parts,
            [
                ("26603", 0, 0, 0, False, colors),
                ("26603", 0, 0, 40, False, colors),
                ("3021", 0, 8, 0, False, None),
                ("3021", 0, 8, 40, False, None),
                ("3710", 0, 16, 20, True, None),
            ],
        )
        if not group and not colors:
            group = _layout(
                parts,
                [
                    ("3021", 0, 0, 0, False, None),
                    ("3021", 0, 0, 40, False, None),
                    ("3710", 0, 8, 20, True, None),
                    ("3010", 0, 16, 20, True, None),
                ],
            )
        return group[:2], "指定颜色的车顶板组合" if colors else "车顶板组合"
    if key == "steering":
        return [p.i for p in parts if p.stem in STEERING], "方向盘件或方向盘总成"
    if key == "seat":
        return list({p.pos: p.i for p in parts if p.stem in SEATS}.values()), "独立座椅件"
    if key == "screen":
        clear = bool(re.search(r"(?:clear|transparent)\s+wind|透明(?:的)?(?:前)?(?:挡风|风挡|前窗)", text))
        return [
            p.i for p in parts if p.stem in WINDSCREENS and (not clear or p.color in TRANS)
        ], "透明色风挡件" if clear else "风挡件"
    if key == "spoiler":
        colors = {0} if re.search(r"\bblack (?:rear )?(?:wing|spoiler)|黑色?的?(?:后)?尾翼", text) else None
        ids = [p.i for p in parts if p.stem in SPOILERS and (not colors or p.color in colors)]
        if ids:
            return ids, "专用扰流板件"
        # A raised transverse strip and two supports on either side, not a flat tile.
        for support, height in (("3024", 8), ("3005", 24)):
            ids = _layout(
                parts,
                [
                    ("3666", 0, 0, 0, True, colors),
                    ("2431", 0, -8, 0, True, colors),
                    (support, 0, 8, -30, None, None),
                    (support, 0, 8, 30, None, None),
                    ("3710", 0, height + 8, 0, True, None),
                ],
            )
            if ids:
                break
        return ids, "双支座与架高横板"
    if key == "bed":
        return _layout(
            parts,
            [
                ("3010", 0, 0, 0, True, None),
                ("3010", 100, 0, 0, True, None),
                ("3010", 50, 0, -30, False, None),
                ("3010", 50, 0, 30, False, None),
                ("3001", 30, 24, 0, True, None),
                ("3001", 70, 24, 0, True, None),
            ],
            open_bed=True,
        ), "带底板的四面围栏和中间开口"
    return _layout(
        parts,
        [
            ("3023b", 0, 0, 0, True, {4, 36}),
            ("3069b", 0, -8, 0, True, {4, 36}),
            ("3023b", 0, 0, 40, True, {1, 33}),
            ("3069b", 0, -8, 40, True, {1, 33}),
        ],
    ), "并列的红蓝灯组"


def inspect_details(prompt, ldr):
    text = (prompt or "").lower().replace("–", "-").replace("‑", "-")
    requests = _references(text)
    if not requests:
        return []
    parts = list(_parts(ldr))
    rows = []
    for key, label in requests.items():
        ids, method = _feature(key, text, parts)
        qty = seat_count(text) if key == "seat" else None
        matched = bool(ids) and (qty is None or len(ids) == qty)
        note = ("识别到" if ids else "未识别到") + method
        if qty is not None:
            note = f"要求 {qty} 个，识别到 {len(ids)} 个独立座椅件"
        rows.append(
            dict(
                key=key,
                label=label,
                matched=matched,
                requested=qty,
                observed=len(ids) if key == "seat" else None,
                ids=ids,
                note=note,
            )
        )
    return rows
