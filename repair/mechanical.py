"""Small, auditable edits to flat LDraw assemblies with matching full reports.

Every proposal is a new version. The original remains available if it fails.
"""

import re
from collections import defaultdict
from dataclasses import dataclass

from assembly.axles import RIM_OFFSET, line
from requirements_parser import PALETTE, normalize_color


@dataclass(frozen=True)
class Proposal:
    action: str
    ldr: str
    details: dict


def _records(text):
    return [s.split() for s in text.splitlines() if s.strip() and s.split()[0] != "0"]


def _stem(p):
    return p[-1].lower().removesuffix(".dat")


def _serialize(parts):
    return "\n".join(" ".join(p) for p in parts) + "\n"


def should_color_seats(model, prompt, target):
    """Only include the two visible black bucket seats on an unconstrained open kart."""
    if not re.search(r"\bkart\b|卡丁车", prompt, re.I) or re.search(
        r"seat|chair|interior|upholstery|内饰|座椅|椅子|座位|坐垫|座垫", prompt, re.I
    ):
        return False
    color = next((r for r in (model["report"] or {}).get("results", []) if r["check"] == "body_color"), {})
    if color.get("code") != "BODY_COLOR_MISMATCH" or not color.get("evidence"):
        return False
    proof = color["evidence"][0]
    if (
        proof.get("observed") != "black"
        or proof.get("expected") != target
        or type(proof.get("observed_share")) not in (int, float)
        or proof["observed_share"] <= 0.5
    ):
        return False
    parts = _records(model["ldr"])
    ids = {i for i, p in enumerate(parts) if _stem(p) == "4079" and p[1] == "0"}
    return len(ids) == 2 and any(
        m.get("color_code") == 0 and ids <= set(_ids(parts, m))
        for m in proof.get("materials") or []
        if type(m) is dict
    )


def match_paint(text, target, *, include_seats=False):
    """Recolor only known opaque panels. Preserve tires, glazing, lights and controls."""
    target = normalize_color(target) if target else None
    if target not in PALETTE:
        return text, []
    color = str(PALETTE[target])
    panels = {
        "3020",
        "3022",
        "3023b",
        "3024",
        "3031",
        "3034",
        "3035",
        "3795",
        "3710",
        "3623",
        "3787",
        "3298",
        "3298p54",
        "4286",
        "3001",
        "3002",
        "3003",
        "3004",
        "3005",
        "3010",
        "30414",
        "3068b",
        "3069b",
        "3070b",
        "3660",
        "3700",
        "2441",
    }
    if include_seats:
        panels.add("4079")
    opaque = {str(c) for c in (*PALETTE.values(), 71, 72)}
    lines, changed, i = [], [], -1
    for raw in text.splitlines(keepends=True):
        p = raw.split()
        if p and p[0] == "1":
            i += 1
            if len(p) == 15 and _stem(p) in panels and p[1] in opaque and p[1] != color:
                p[1] = color
                raw = " ".join(p) + raw[len(raw.rstrip("\r\n")) :]
                changed.append(i)
        lines.append(raw)
    return "".join(lines), changed


def _frame(parts, anchor):
    """Return a rigid change of coordinates to the base plate's upright frame."""
    import numpy as np
    from scipy.spatial.transform import Rotation

    origin = np.asarray(parts[anchor][2:5], dtype=float)
    basis = np.asarray(parts[anchor][5:14], dtype=float).reshape(3, 3)
    if not np.allclose(basis.T @ basis, np.eye(3), atol=2e-6) or np.linalg.det(basis) < 0:
        return None
    inverse = Rotation.from_matrix(basis).as_matrix().T
    result = []
    for p in parts:
        xyz = inverse @ (np.asarray(p[2:5], dtype=float) - origin)
        # Snap only the six-decimal LDraw round-off at stud/half-LDU positions.
        snapped = np.round(xyz * 2) / 2
        xyz = np.where(np.abs(xyz - snapped) < 0.0001, snapped, xyz)
        rot = inverse @ np.asarray(p[5:14], dtype=float).reshape(3, 3)
        nearest = np.round(rot)
        rot = np.where(np.abs(rot - nearest) < 2e-6, nearest, rot)
        result.append(line(_stem(p), p[1], *xyz, rot.ravel()).split())
    return result


def _panels(parts, checks):
    """Raise embedded slope panels exactly to the top of their support plates."""
    by_panel = defaultdict(set)
    anchors = [i for i, p in enumerate(parts) if _stem(p) == "2441"]
    if len(anchors) != 1:
        return None
    local = _frame(parts, anchors[0])
    if local is None:
        return None
    for detail in checks["static_collision"]["evidence"]:
        pair = detail.get("part_ids", [])
        if len(pair) != 2 or any(type(i) is not int or not 0 <= i < len(local) for i in pair):
            return None
        a, b = pair
        if _stem(local[b]) == "4286":
            a, b = b, a
        if _stem(local[a]) != "4286" or _stem(local[b]) not in ("3623", "3024", "3023b"):
            return None
        by_panel[a].add(b)
    if not by_panel:
        return None
    for i, supports in by_panel.items():
        if not {"3623", "3023b"} <= {_stem(local[j]) for j in supports}:
            return None
        piece = local[i]
        if tuple(map(float, piece[5:14])) != (1, 0, 0, 0, 1, 0, 0, 0, 1):
            return None
        top = min(float(local[j][3]) for j in supports)
        if top - 24 - float(piece[3]) != -16:
            return None
        piece[3] = f"{top - 24:.12g}"
    return Proposal(
        "RESEAT_PANELS",
        _serialize(local),
        dict(moved=sorted(by_panel), lift_ldu=16, upright_anchor=anchors[0]),
    )


def _ids(parts, row, key="part_ids"):
    ids = row.get(key, ())
    if not isinstance(ids, (tuple, list)) or any(type(i) is not int or not 0 <= i < len(parts) for i in ids):
        return ()
    return tuple(ids)


def _deduplicate(parts, item):
    redundant = set()
    for row in item.get("evidence", []):
        pair = _ids(parts, row)
        if len(set(pair)) != 2 or parts[pair[0]] != parts[pair[1]]:
            return None
        redundant.add(max(pair))
    if redundant:
        return Proposal(
            "DEDUPLICATE",
            _serialize([p for i, p in enumerate(parts) if i not in redundant]),
            {"removed": sorted(redundant)},
        )
    return None


def _free_bearing(parts, item):
    changed = set()
    for row in item.get("evidence", []):
        if row.get("code") not in ("AXIS_LOCKED", "FIXED_PATH_LOCK") or row.get("status") != "FAIL":
            continue
        path = _ids(parts, row, "locked_path")
        shafts = _ids(parts, row, "shaft_ids")
        if len(shafts) != 1 or shafts[0] not in path or _stem(parts[shafts[0]]) not in RIM_OFFSET:
            return None
        ids = [i for i in path if _stem(parts[i]) == "32064b"]
        if len(ids) != 1:
            return None
        changed.update(ids)
    if changed:
        for i in changed:
            parts[i][-1] = "3700.dat"
        return Proposal("REPLACE_BEARING", _serialize(parts), {"changed": sorted(changed)})
    return None


def _cross_bearing(parts, checks):
    """A cross-hole brick around an axle can block the mount before the turn test."""
    from math import dist

    failed = [r for r in checks["mount"].get("evidence", []) if r.get("status") == "FAIL"]
    if len(failed) != 1 or failed[0].get("code") != "CROSS_MISALIGNED":
        return None
    row = failed[0]
    pair = _ids(parts, row)
    supports = [i for i in pair if _stem(parts[i]) == "32064b"]
    shafts = [i for i in pair if _stem(parts[i]) in RIM_OFFSET]
    if len(pair) != 2 or len(shafts) != 1 or len(supports) != 1:
        return None
    groups = [
        r
        for r in checks.get("rotation", {}).get("evidence", [])
        if r.get("target_id") == row.get("target_id")
        and r.get("module") == "shared_axle"
        and r.get("code") == "CROSS_MISALIGNED"
        and _ids(parts, r, "shaft_ids") == tuple(shafts)
    ]
    if len(groups) != 1:
        return None
    other = _ids(parts, groups[0], "support_ids")
    rims = _ids(parts, groups[0], "wheel_ids")
    if (
        not other
        or len(set(rims)) != 2
        or any(_stem(parts[i]) != "3482" for i in rims)
        or any(_stem(parts[i]) != "3700" for i in other)
    ):
        return None
    bad = supports[0]
    # Require an adjacent matching Technic support on the same shaft.
    if not any(
        parts[bad][5:14] == parts[i][5:14]
        and abs(dist(tuple(map(float, parts[bad][2:5])), tuple(map(float, parts[i][2:5]))) - 20) < 0.01
        for i in other
    ):
        return None
    parts[bad][-1] = "3700.dat"
    return Proposal("REPLACE_BEARING", _serialize(parts), dict(changed=[bad], method="cross_misaligned"))


def _retile(parts, a, b):
    """Replace a 2x4 underneath an interior 1x2 by disjoint, colour-preserving plates."""
    if {_stem(parts[i]) for i in (a, b)} != {"3020", "3023b"}:
        return None
    from assembly.axles import ACROSS

    large, small = (a, b) if _stem(parts[a]) == "3020" else (b, a)
    aligned = _frame(parts, large)
    if not aligned:
        return None
    x, y, z = map(float, aligned[small][2:5])
    if y or z or abs(x) != 10 or abs(float(aligned[small][7])) != 1:
        return None
    paint = parts[large][1]
    # The two remaining spans are one and two studs, respectively.
    kept = [p for j, p in enumerate(aligned) if j != large]
    new = [line("3023b", paint, x * 3, 0, 0, ACROSS), line(3022, paint, -2 * x, 0, 0)]
    return Proposal(
        "DEDUPLICATE",
        _serialize(kept) + "\n".join(new) + "\n",
        dict(removed=[large], retained=[small], added=2, method="retile_plate"),
    )


def _occupied_mounts(parts, hits, placement, plates):
    """Resolve at most two competing mounts, with geometrically redundant simple pieces."""
    if len(hits) > 2:
        return None
    # Preserve the feature that makes a connection possible, e.g. a jumper's centre stud.
    priority = {("3023b", "3794b"), ("2412b", "2432"), ("3794b", "3787")}
    pairs = [_ids(parts, r) for r in hits]
    if any(len(pair) != 2 or len(set(pair)) != 2 for pair in pairs):
        return None
    drop = set()
    functional = False
    for a, b in pairs:
        for i, j in ((a, b), (b, a)):
            kind = _stem(parts[i]), _stem(parts[j])
            equal_color = parts[i][1] == parts[j][1]
            preferred = kind in priority
            if not preferred and not (equal_color and set(kind) <= plates):
                continue
            fa, va = placement(i)
            fb, vb = placement(j)
            if not fa or not fa <= fb or any(abs(x - y) > 0.00001 for x, y in zip(va, vb)):
                continue
            if preferred:
                if not equal_color and (
                    kind != ("3023b", "3794b")
                    or not any(i in pair and any(_stem(parts[q]) == "50950" for q in pair) for pair in pairs)
                ):
                    continue
                functional = True
            elif fa == fb:
                continue
            drop.add(i)
            break
    if not drop or not functional or any(len(drop.intersection(pair)) != 1 for pair in pairs):
        return None
    return Proposal(
        "DEDUPLICATE",
        _serialize([p for i, p in enumerate(parts) if i not in drop]),
        dict(removed=sorted(drop), method="competing_sockets"),
    )


def _flat_collision(parts, check):
    """Resolve coincident stud-grid footprints, preserving printed and functional parts."""
    import numpy as np
    from bricknet.data import load_catalog, load_connectors

    hits = [row for row in check.get("evidence", []) if row.get("status") == "FAIL"]
    if not 1 <= len(hits) <= 2 or any(r.get("category") != "rigid" for r in hits):
        return None
    pair = _ids(parts, hits[0])
    if len(pair) != 2 or len(set(pair)) != 2:
        return None
    a, b = pair
    stems = {_stem(parts[i]) for i in pair}
    plates = {"3024", "3023b", "3022", "3020", "3021", "3623", "3710", "3795", "3032", "3035"}
    printed = "3010" in stems and bool(stems & {"3010p08", "3010p09"})
    steering = "3829c01" in stems and bool(stems & plates)
    catalog = load_catalog()
    connectors = load_connectors()

    def placement(i):
        p = parts[i]
        basis = np.array(p[5:14], dtype=float).reshape(3, 3)
        origin = np.array(p[2:5], dtype=float)
        sockets = connectors[catalog.stem_to_id[_stem(p)]][("hole", None)]
        footprint = {tuple(np.round(origin + basis @ f[:3, 3], 5)) for f in sockets}
        return footprint, basis[:, 1]

    if len(hits) > 1 or not (printed or steering or stems <= plates):
        return _occupied_mounts(parts, hits, placement, plates)
    fa, va = placement(a)
    fb, vb = placement(b)
    if not fa or not fb or not np.allclose(va, vb):
        return None
    if steering:
        wheel = a if _stem(parts[a]) == "3829c01" else b
        # Install the steering unit on top of the plate rather than in its layer.
        if not (fa <= fb if wheel == a else fb <= fa):
            return None
        item = parts[wheel]
        loc = np.asarray(item[2:5], dtype=float) - va * 8
        item[2:5] = [f"{x:.12g}" for x in loc]
        return Proposal("MOVE_OBSTACLE", _serialize(parts), dict(moved=[wheel], lift_ldu=8))
    if parts[a][1] != parts[b][1]:
        return _retile(parts, a, b)
    if printed and fa == fb:
        drop = a if _stem(parts[a]) == "3010" else b
    elif stems <= plates and (fa < fb or fb < fa):
        # Same-colour rectangular plate entirely within another, same layer.
        drop = a if fa < fb else b
    else:
        return None
    return Proposal(
        "DEDUPLICATE",
        _serialize([p for j, p in enumerate(parts) if j != drop]),
        dict(removed=[drop], method="coincident_footprint"),
    )


def _tilted_on_bare_rim(checks, paired, bare):
    """A settled car can rest on the bare rim and lift the opposite, intact tyre."""
    stability = checks.get("stability", {})
    evidence = stability.get("evidence", [])
    if not (
        stability.get("status") == "FAIL"
        and stability.get("code") == "EXCESSIVE_TILT"
        and evidence
        and evidence[0].get("settled") is True
        and checks.get("rotation", {}).get("status") == "PASS"
    ):
        return False
    ground = [r for r in checks["ground_contact"]["evidence"] if "wheel_id" in r]
    if len(ground) != len(paired):
        return False
    seen, lifted = set(), []
    for row in ground:
        rim, surface = row.get("wheel_id"), row.get("surface_id")
        if type(rim) is not int or type(surface) is not int or rim not in paired or rim in seen:
            return False
        seen.add(rim)
        if surface != (bare if rim == bare else paired[rim][0]):
            return False
        if row.get("status") == "FAIL" and row.get("code") == "WHEEL_LIFTED":
            lifted.append(rim)
        elif row.get("status") != "PASS" or row.get("code") != "OK":
            return False
    return len(lifted) == 1 and lifted[0] != bare


def _wheel(parts, checks):
    """Only complete known axles with 3482/3483 pairs and a unique peer."""
    from math import dist

    def pos(i):
        return tuple(map(float, parts[i][2:5]))

    wheels = checks.get("wheel_count", {}).get("evidence", [])
    if len(wheels) != 1 or wheels[0].get("expected") != 4:
        return None
    rims = set(_ids(parts, wheels[0]))
    groups = checks.get("rotation", {}).get("evidence", [])
    if (
        len(groups) != 2
        or len(rims) != wheels[0].get("observed")
        or any(_stem(parts[i]) != "3482" for i in rims)
    ):
        return None
    if set().union(*(_ids(parts, row, "wheel_ids") for row in groups)) != rims:
        return None
    tyres = [i for i, p in enumerate(parts) if _stem(p) == "3483"]
    paired = {rim: [t for t in tyres if dist(pos(t), pos(rim)) < 0.001] for rim in rims}
    if (
        len(tyres) != 3
        or any(len(group) > 1 for group in paired.values())
        or sorted(t for group in paired.values() for t in group) != tyres
    ):
        return None
    for row in groups:
        ids = _ids(parts, row, "wheel_ids")
        shafts = _ids(parts, row, "shaft_ids")
        if len(shafts) != 1 or _stem(parts[shafts[0]]) not in RIM_OFFSET:
            return None
        offset = RIM_OFFSET[_stem(parts[shafts[0]])]
        for rim in ids:
            if abs(dist(pos(rim), pos(shafts[0])) - offset) > 0.01:
                return None
    lifted = {
        x.get("wheel_id")
        for x in checks.get("ground_contact", {}).get("evidence", [])
        if x.get("code") == "WHEEL_LIFTED"
        and x.get("status") == "FAIL"
        and x.get("wheel_id") == x.get("surface_id")
        and type(x.get("wheel_id")) is int
    }
    if len(rims) == 4:
        missing = [i for i in rims if not paired[i]]
        if len(missing) != 1:
            return None
        rim = missing[0]
        if lifted != {rim} and not _tilted_on_bare_rim(checks, paired, rim):
            return None
        colors = {parts[i][1] for i in tyres}
        if len(colors) != 1:
            return None
        parts.append(["1", colors.pop(), *parts[rim][2:14], "3483.dat"])
        return Proposal("ADD_TYRE", _serialize(parts), dict(rim=rim, added=1))
    if len(rims) == 3:
        one = [row for row in groups if len(row.get("wheel_ids", [])) == 1]
        if len(one) != 1:
            return None
        axle = one[0]["shaft_ids"][0]
        existing = one[0]["wheel_ids"][0]
        other = [i for i in rims if i != existing]
        # Preserve the handedness of the wheel at the same side of the other axle.
        delta = tuple(a - b for a, b in zip(pos(axle), pos(existing)))
        expected = tuple(a + b for a, b in zip(pos(axle), delta))
        other_center = [sum(v) / 2 for v in zip(*(pos(i) for i in other))]
        peers = [i for i in other if dist([a - b for a, b in zip(pos(i), other_center)], delta) < 0.01]
        if len(peers) != 1:
            return None
        peer = peers[0]
        for i in (peer, paired[peer][0]):
            parts.append([*parts[i][:2], *(f"{v:.10g}" for v in expected), *parts[i][5:]])
        return Proposal("ADD_WHEEL", _serialize(parts), dict(shaft=axle, referenced_rim=peer, added=2))
    return None


def propose(model):
    report = model["report"]
    if not report:
        return None
    checks = {row["check"]: row for row in report["results"]}
    parts = _records(model["ldr"])
    if not parts or any(p[0] != "1" or len(p) != 15 for p in parts):
        return None
    if checks.get("parse", {}).get("status") != "PASS":
        return None
    if checks.get("duplicate", {}).get("status") == "FAIL":
        return _deduplicate(parts, checks["duplicate"])
    if checks.get("static_collision", {}).get("status") == "FAIL":
        return _panels(parts, checks) or _flat_collision(parts, checks["static_collision"])
    if checks.get("mount", {}).get("status") == "FAIL":
        return _cross_bearing(parts, checks)
    if checks.get("rotation", {}).get("status") == "FAIL":
        return _free_bearing(parts, checks["rotation"])
    if any(checks.get(key, {}).get("status") == "FAIL" for key in ("wheel_count", "ground_contact")):
        return _wheel(parts, checks)
    return None
