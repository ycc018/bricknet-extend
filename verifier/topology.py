"""平铺 LDraw 输入、连通性与放置几何。"""

from itertools import combinations

import numpy as np
from bricknet import load_catalog, parse_ldr
from bricknet.collision import data_dir, penetration
from bricknet.data import load_aliases


# LDraw 位姿舍入及碰撞网格计算的数值余量，独立于机械容差。
DEPTH_EPS_LDU = 1e-4

# 已核对两侧轮位的整件底板和支座。可计数，但不能拆出内部活动关节。
TWIN_HOLDERS = {"122c01", "122c02", "122c03", "122c04", "122c05", "122c06",
                "3137c01", "3137c03", "3137c05"}
BELT_TYRE = "technic wedge belt wheel tyre"


def parse_model(text):
    # BrickNet 会忽略非 1 型行并用 SVD 正交化，先区分非法位姿与不支持的输入。
    rows = []
    catalog = load_catalog()
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.split()
        if not fields or fields[0] == "0":
            continue
        if fields[0] != "1":
            return None, dict(status="UNKNOWN", reason="UNSUPPORTED_RECORD", line=line)
        if len(fields) != 15:
            return None, dict(status="FAIL", reason="INVALID_PART_RECORD", line=line)
        stem = fields[14].lower().removesuffix(".dat")
        if stem not in catalog.stem_to_id and stem not in load_aliases():
            return None, dict(status="UNKNOWN", reason="UNSUPPORTED_PART", line=line, model=stem)
        try:
            int(fields[1])
            pose = np.array(fields[2:14], dtype=float)
        except ValueError as error:
            return None, dict(status="FAIL", reason="INVALID_NUMBER", line=line, detail=str(error))
        rotation = pose[3:].reshape(3, 3)
        if not np.isfinite(pose).all() or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4):
            return None, dict(status="FAIL", reason="INVALID_POSE", line=line)
        rows.append(" ".join(fields))
    if not rows:
        return None, dict(status="FAIL", reason="EMPTY_MODEL")
    g = parse_ldr("\n".join(rows))
    if np.any(np.linalg.det(g.transforms[:, :3, :3]) < 0):
        return None, dict(status="UNKNOWN", reason="MIRRORED_GEOMETRY")
    return g, dict(status="PASS", parts=len(rows), edges=len(g.edges))


def topology(g, required_wheels):
    catalog = load_catalog()
    models = [catalog.id_to_stem[pid] for pid in g.part_ids]
    names = [catalog.id_to_name[pid] for pid in g.part_ids]
    missing = [i for i, stem in enumerate(models) if not (data_dir() / "cvx" / f"{stem}.cvx.obj").is_file()]
    # 轮胎不单独计数。2496 是共用一根杆的两个轮位，整件可绕杆旋转。
    wheels = {i for i, name in enumerate(names)
              if name.startswith("wheel ") and not name.startswith("wheel cover ")}
    # 裸带轮也用于传动，只有与专用轮胎直接配合时才计作轮位。
    for e in g.edges:
        if e["family"] == "fixed":
            a, b = int(e["a"]), int(e["b"])
            if names[a] == BELT_TYRE:
                a, b = b, a
            if names[b] == BELT_TYRE and names[a].startswith("technic wedge belt wheel -"):
                wheels.add(a)
    integrated = [i for i, name in enumerate(names)
                  if "wheels" in name.split() and "wheels holder" not in name
                  and "sticker" not in name and not name.startswith("wheelbarrow for ")]
    checks = {
        "connectivity": dict(status="PASS" if len(g.components) == 1 else "FAIL", components=g.components),
    }
    if required_wheels is not None or wheels or integrated:
        known = {i for i in integrated if models[i] in TWIN_HOLDERS}
        unresolved = sorted(set(integrated) - known)
        paired = known | {i for i in wheels if models[i] == "2496"}
        detected = sorted(wheels | known)
        count = len(detected) + len(paired)
        status = "UNKNOWN" if unresolved else "PASS"
        if required_wheels is not None and (count > required_wheels or
                                            (not unresolved and count != required_wheels)):
            status = "FAIL"
        checks["wheel_count"] = dict(status=status, expected=required_wheels,
                                     detected=detected, identified_count=count, paired=sorted(paired),
                                     integrated=integrated, unresolved=unresolved)
    return models, checks, wheels, integrated, missing


def overlap_limit(cfg, category):
    return cfg["static_tolerance_ldu"] if category == "rigid" else cfg["fit_tolerance_ldu"]


def placements(g, models, bodies, connections, missing, cfg, *, depth_at=None):
    """在刚体划分后使用直接连接证据，不豁免同一刚体或已连接的零件。"""
    body = {i: k for k, group in enumerate(bodies) for i in group}
    links = {}
    for idx, edge in enumerate(connections):
        links.setdefault(tuple(sorted(edge["parts"])), []).append(idx)
    duplicates, hits, fits = [], [], []
    normal, fit = cfg["static_tolerance_ldu"], cfg["fit_tolerance_ldu"]
    for i, j in combinations(range(len(models)), 2):
        duplicate = models[i] == models[j] and np.array_equal(g.transforms[i], g.transforms[j])
        if duplicate:
            duplicates.append([i, j])
        if i in missing or j in missing:
            continue
        depth = (depth_at(i, j) if depth_at is not None else
                 penetration(g.part_ids[i], g.transforms[i], g.part_ids[j], g.transforms[j]))
        if depth <= min(normal, fit) + DEPTH_EPS_LDU:
            continue
        indices = links.get((i, j), [])
        edges = [connections[n] for n in indices]
        kinds = {e["kind"] for e in edges}
        if duplicate or "invalid" in kinds:
            category = "rigid"
        elif any(e.get("tyre") is not None for e in edges):
            category = "wheel_tyre"
        elif "wheel_clip" in kinds:
            category = "wheel_clip"
        elif any(e["family"] == "axle" and e["kind"] in ("pivot", "fixed") for e in edges):
            category = "axle_fit"
        elif "pivot" in kinds:
            category = "pivot"
        elif "fixed" in kinds:
            category = "fixed"
        else:
            category = "rigid"
        limit = overlap_limit(cfg, category)
        pair = dict(parts=[i, j], models=[models[i], models[j]], same_body=body[i] == body[j],
                    edges=indices, connection_kinds=sorted(kinds), duplicate=duplicate,
                    category=category, depth_ldu=depth, tolerance_ldu=limit)
        if depth > limit + DEPTH_EPS_LDU:
            hits.append(dict(pair, excess_ldu=depth - limit))
        elif depth > normal + DEPTH_EPS_LDU:
            fits.append(pair)
    return dict(duplicates=dict(status="FAIL" if duplicates else "PASS", pairs=duplicates),
                static_collision=dict(status="FAIL" if hits else "UNKNOWN" if missing else "PASS",
                                      collisions=hits, fit_overlaps=fits, missing_meshes=missing))
