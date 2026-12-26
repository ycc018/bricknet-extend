"""Recover a serviceable mounting plane from a verified four-wheel assembly.

This fallback reads contact evidence and the part connector catalogue. It never
assumes a particular candidate number, file name, order, or generation prefix.
"""

from collections import Counter

from assembly.axles import ACROSS, I, Layout, TREAD_ANGLE, axles, line
from .mechanical import Proposal, _frame, _ids, _records, _serialize, _stem

# Known wheel platforms in the catalogue. Their local X is the axle direction.
TWIN = {"122c01", "122c02", "122c03", "122c04"}
CLIP = {"4600", "6157", "11002", "2441"}
TYRES = {"3641", "59895", "87414", "50951", "30028b", "6015", "87697", "92409"}
RIMS = {"4624", "4624c02", "30027b", "30027a", "93595", "93593", "50944p01", "6014a", "6014b", "74967"}


def _complete_module(parts, checks, count):
    """Validate the whole set before removing a single wheel or axle."""
    wheels = _ids(parts, count)
    rotation = checks["rotation"]
    pairs = _ids(parts, count, "two_position_part_ids")
    if len(pairs) == 2 and len(set(pairs)) == 2 and sorted(pairs) == sorted(wheels):
        rows = rotation.get("evidence", [])
        if (
            rotation["status"] != "UNKNOWN"
            or len(rows) != 1
            or rows[0].get("cause") != "INTEGRATED_WHEELS"
            or sorted(_ids(parts, rows[0])) != sorted(pairs)
        ):
            return None
        if len({_stem(parts[i]) for i in pairs}) != 1 or _stem(parts[pairs[0]]) not in TWIN:
            return None
        # Check the two opposite tyre origins in each holder's own local frame.
        tyres = {j for j, part in enumerate(parts) if _stem(part) in TYRES}
        removed = set(pairs) | tyres
        if {i for i, p in enumerate(parts) if _stem(p) in CLIP | TWIN | TYRES | RIMS} != removed:
            return None
        for i in pairs:
            local = _frame(parts, i)
            if local is None:
                return None
            near = {j for j in tyres if _pos(local[j]) in ((-31, 6, 0), (31, 6, 0))}
            expected = 2 if _stem(parts[i]) in {"122c01", "122c02"} else 0
            if len(near) != expected or len({_pos(local[j]) for j in near}) != expected:
                return None
            tyres -= near
        if tyres:
            return None
        return sorted(pairs), removed

    if (
        len(wheels) not in (2, 4)
        or len(wheels) != count.get("observed")
        or len(set(wheels)) != len(wheels)
        or pairs
        or rotation["status"] != "PASS"
    ):
        return None
    supports = Counter()
    remaining = set(wheels)
    removed = set()
    for row in rotation.get("evidence", []):
        s, w, t = (_ids(parts, row, key) for key in ("support_ids", "wheel_ids", "tyre_ids"))
        if (
            row.get("module") != "wheel_clip"
            or row.get("status") != "PASS"
            or len(s) != 1
            or len(w) != 1
            or len(t) > 1
            or w[0] not in remaining
            or row.get("shaft_ids") != []
            or not isinstance(row.get("tyre_ids"), list)
            or len(t) != len(row["tyre_ids"])
        ):
            return None
        if (
            _stem(parts[s[0]]) not in CLIP
            or _stem(parts[w[0]]) not in RIMS
            or t
            and (_stem(parts[t[0]]) not in TYRES or t[0] in removed or _pos(parts[t[0]]) != _pos(parts[w[0]]))
        ):
            return None
        remaining.remove(w[0])
        supports[s[0]] += 1
        removed.update(s + w + t)
    kinds = {_stem(parts[i]) for i in supports}
    if remaining or len(kinds) != 1:
        return None
    if sorted(supports.values()) != ([4] if kinds == {"2441"} else [2] * (len(wheels) // 2)):
        return None
    if {i for i, p in enumerate(parts) if _stem(p) in CLIP | TWIN | TYRES | RIMS} != removed:
        return None
    return sorted(supports), removed


def _pos(p):
    return tuple(map(float, p[2:5]))


def _holes(parts, height):
    """Stud grid positions on downward, level mounting sockets; ignore side-facing holes."""
    import numpy as np
    import bricknet as bn
    from bricknet.data import load_connectors

    catalogue, frames = bn.load_catalog(), load_connectors()
    holes = set()
    for p in parts:
        ident = catalogue.stem_to_id.get(_stem(p))
        if ident is None:
            continue
        origin = np.asarray(_pos(p))
        rotation = np.asarray(p[5:14], dtype=float).reshape(3, 3)
        for frame in frames.get(ident, {}).get(("hole", None), ()):
            x, y, z = rotation @ frame[:3, 3] + origin
            if abs(y - height) <= 0.001 and (rotation @ frame[:3, 1])[1] >= 0.9999:
                holes.add((round(float(x), 4), round(float(z), 4)))
    return holes


def _grid_center(holes, nominal):
    # Keep the 2x6 spine on the original centreline. Prefer wide longitudinal
    # support, then the smallest distance to the old wheelbase centre.
    choices = set()
    for x, z in holes:
        if abs(x) != 10:
            continue
        for offset in (-50, -30, -10, 10, 30, 50):
            center = z - offset
            if abs(center - nominal) <= 20.001:
                choices.add(center)
    ranked = []
    for center in choices:
        positions = [
            d for d in (-50, -30, -10, 10, 30, 50) if all((x, center + d) in holes for x in (-10, 10))
        ]
        if not positions or len(positions) < 2 or positions[0] >= 0 or positions[-1] <= 0:
            continue
        ranked.append(((len(positions), positions[-1] - positions[0], -abs(center - nominal)), center))
    ranked.sort(reverse=True)
    if not ranked:
        return None
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        # Symmetric, odd-stud spacing. Align the spine with the body, or
        # decline to guess if the body offers no unique extra evidence.
        return None
    return ranked[0][1]


def _recover_mount(parts, holders, removed, checks, hits):
    """Find the single intact 2x2 mounting footprint when an entire axle is missing or crossed."""
    stem = _stem(parts[holders[0]])
    if stem not in ("4600", "6157", "11002") or checks.get("mount", {}).get("status") != "PASS":
        return None
    if len(holders) == 1:
        if (
            checks.get("ground_contact", {}).get("code") != "CHASSIS_GROUNDED"
            or checks["wheel_count"]["status"] != "FAIL"
            or hits
        ):
            return None
    elif len(holders) != 2 or not hits:
        return None
    fits = []
    for anchor in holders:
        local = _frame(parts, anchor)
        if local is None:
            continue
        if len(holders) == 2:
            # Only consider the lower of two perpendicular, upright mounting brackets.
            other = next(i for i in holders if i != anchor)
            rotation = tuple(map(float, local[other][5:14]))
            x, y, z = _pos(local[other])
            if (
                rotation not in (ACROSS, (0, 0, 1, 0, 1, 0, -1, 0, 0))
                or y >= 0
                or not any(other in pair for pair in hits)
                or abs(x) > 60
                or abs(z) > 60
            ):
                continue
        body = [p for i, p in enumerate(local) if i not in removed]
        h = 0 if stem == "4600" else 8
        holes = _holes(body, h)
        center = _grid_center(holes, 0)
        if center is None or not {(x, center + d) for x in (-10, 10) for d in (-10, 10)} <= holes:
            continue
        fits.append((anchor, body, h, center))
    return fits[0] if len(fits) == 1 else None


def exchange(model):
    report = model["report"]
    if not report:
        return None
    checks = {r["check"]: r for r in report["results"]}
    if (
        any(checks.get(k, {}).get("status") != "PASS" for k in ("parse", "connectivity", "duplicate"))
        or "rotation" not in checks
        or "wheel_count" not in checks
    ):
        return None
    count = checks["wheel_count"].get("evidence", [])
    if len(count) != 1 or count[0].get("observed") not in (2, 4) or count[0].get("expected") != 4:
        return None
    if checks["wheel_count"]["status"] != ("PASS" if count[0]["observed"] == 4 else "FAIL"):
        return None
    parts = _records(model["ldr"])
    if not parts or any(p[0] != "1" or len(p) != 15 for p in parts):
        return None
    module = _complete_module(parts, checks, count[0])
    if module is None:
        return None
    holders, removed = module
    if len(parts) <= len(removed):
        return None
    # This operation cannot fix body-on-body collisions.
    hits = []
    static = checks.get("static_collision", {})
    if static.get("status") == "FAIL":
        hits = [_ids(parts, row) for row in static.get("evidence", []) if row.get("status") == "FAIL"]
        if not hits or any(len(pair) != 2 or not removed.intersection(pair) for pair in hits):
            return None
    elif static.get("status") != "PASS":
        return None

    anchor = holders[0]
    aligned = _frame(parts, anchor)
    if aligned is None:
        return None
    body = [p for i, p in enumerate(aligned) if i not in removed]
    stem = _stem(parts[anchor])
    base = []
    method = "mount_plane"
    dz = None
    if stem == "2441":
        # The integrated plate carries the body at two heights. Only bridge a
        # known front overhang if both fixing rows on its underside are present.
        if checks.get("ground_contact", {}).get("code") not in ("CHASSIS_GROUNDED", "LOW_CLEARANCE") or not {
            (-10, -60),
            (10, -60),
            (-10, -40),
            (10, -40),
        } <= _holes(body, 0):
            return None
        base = [line(3022, 71, 0, 0, -50), line(3032, 71, 0, 8, 10, ACROSS)]
        z, height = 10, 16
    elif len(holders) == 1 or (stem in CLIP and _pos(aligned[holders[1]])[1] != 0):
        recovered = _recover_mount(parts, holders, removed, checks, hits)
        if not recovered:
            return None
        anchor, body, height, z = recovered
        method = "recovered_mounts"
    else:
        other = aligned[holders[1]]
        x, y, dz = _pos(other)
        if (
            x
            or y
            or abs(dz) not in (40, 60, 80, 100, 120, 140)
            or tuple(map(float, other[5:14])) not in (I, (-1, 0, 0, 0, 1, 0, 0, 0, -1))
        ):
            return None
        height = 8 if stem in ("6157", "11002") else 0
        holes = _holes(body, height)
        z = _grid_center(holes, dz / 2)
        if z is None:
            # Resolve tied odd-stud offsets with the centreline of one
            # unambiguous 4x8 or 4x10 deck lying above both supports.
            decks = [
                _pos(p)[2]
                for p in body
                if _stem(p) in ("3035", "3030")
                and _pos(p)[0] == 0
                and abs(_pos(p)[2] - dz / 2) <= 10
                and _pos(p)[1] < height
            ]
            if len(decks) == 1:
                z = _grid_center(holes, decks[0])
        if z is None:
            return None
        # A central cross-plate may sit one layer below the original two holders.
        # Mount to its underside instead of intersecting that plate.
        if stem == "4600":
            below = _holes(body, height + 8)
            new_center = _grid_center(below, dz / 2)
            if new_center is not None and any(
                _stem(p) in ("3020", "3022")
                and _pos(p)[1] == height
                and _pos(p)[0] == 0
                and _pos(p)[2] == new_center
                for p in body
            ):
                z, height = new_center, height + 8
            elif below and abs(dz) == 40:
                # One original foot extends the underside beyond the old axle pair.
                # Add the missing foot at the opposite holder's verified socket.
                feet = [_pos(p)[2] for p in body if _stem(p) == "3022" and _pos(p)[:2] == (0, height)]
                if len(feet) != 1:
                    return None
                side = feet[0]
                attach = dz if side == -dz else 0 if side == 2 * dz else None
                if attach is None or not {(x, attach + d) for x in (-10, 10) for d in (-10, 10)} <= holes:
                    return None
                base = [line(3022, 71, 0, height, attach)]
                z, height = (side + attach) / 2, height + 8
    if checks["rotation"]["status"] == "PASS":
        # Validate support-to-wheel and wheel-to-tyre associations against the
        # assembly itself, independent of the report's ordering or index claims.
        from verifier.topology import parse_model

        graph, _ = parse_model(model["ldr"])
        if graph is None:
            return None
        links = {frozenset((int(edge["a"]), int(edge["b"]))) for edge in graph.edges}
        for row in checks["rotation"]["evidence"]:
            (rim,) = row["wheel_ids"]
            if any(frozenset((rim, i)) not in links for i in row["support_ids"] + row["tyre_ids"]):
                return None
    spacers = ((3795, 8),) * 3
    if any(_stem(p) == "4212b" for p in body):
        # Recessed 4x10 chassis. Its underside projects below the holder sockets.
        # Rebuild the two feet in their original locations and bridge them below the recess.
        if (
            stem not in TWIN
            or dz is None
            or abs(dz) != 120
            or z != dz / 2
            or not any(_stem(p) == "4212b" and _pos(p) == (0, -8, z) for p in body)
        ):
            return None
        base = [line(3022, 0, 0, h, d) for h in (0, 8) for d in (0, dz)] + [line(3034, 0, 0, 16, z, ACROSS)]
        height, spacers = 24, ()
    addon = base + axles(0, height, z, Layout("", "", I, spacers, turn=True), flat=True)
    text = _serialize(body) + "\n".join(addon) + "\n"
    return Proposal(
        "REFIT_AXLES",
        text,
        dict(
            holders=holders,
            replacement="3795",
            removed=sorted(removed),
            anchor=anchor,
            added=len(addon),
            preserved=len(body),
            wheel_phase_deg=TREAD_ANGLE,
            method=method,
            attachment_ldu=[0, height, z],
            spacer_ldu=24,
        ),
    )
