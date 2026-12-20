"""平铺 LDraw 输入、连通性与放置几何。"""

from itertools import combinations

import numpy as np
from bricknet import load_catalog, parse_ldr
from bricknet.collision import data_dir, penetration
from bricknet.data import load_aliases


# LDraw 位姿舍入及碰撞网格计算的数值余量，独立于机械容差。
DEPTH_EPS_LDU = 1e-4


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


def topology(g, cfg, required_wheels):
    catalog = load_catalog()
    models = [catalog.id_to_stem[pid] for pid in g.part_ids]
    names = [catalog.id_to_name[pid] for pid in g.part_ids]
    missing = [i for i, stem in enumerate(models) if not (data_dir() / "cvx" / f"{stem}.cvx.obj").is_file()]
    duplicates, hits = [], []
    for i, j in combinations(range(len(models)), 2):
        if models[i] == models[j] and np.array_equal(g.transforms[i], g.transforms[j]):
            duplicates.append([i, j])
        if i in missing or j in missing:
            continue
        depth = penetration(g.part_ids[i], g.transforms[i], g.part_ids[j], g.transforms[j])
        if depth > cfg["static_tolerance_ldu"] + DEPTH_EPS_LDU:
            hits.append(dict(parts=[i, j], depth_ldu=depth))

    # 轮毂和其上的轮胎只计一个轮位。不能从一体式底座猜出内部轮数。
    wheels = {i for i, name in enumerate(names)
              if name.startswith("wheel ") and not name.startswith("wheel cover ")}
    integrated = [i for i, name in enumerate(names)
                  if "wheels" in name.split() and "wheels holder" not in name
                  and "sticker" not in name and not name.startswith("wheelbarrow for ")]
    checks = {
        "connectivity": dict(status="PASS" if len(g.components) == 1 else "FAIL", components=g.components),
        "duplicates": dict(status="FAIL" if duplicates else "PASS", pairs=duplicates),
        "static_collision": dict(status="FAIL" if hits else "UNKNOWN" if missing else "PASS",
                                 collisions=hits, missing_meshes=missing),
    }
    if required_wheels is not None or wheels or integrated:
        status = "UNKNOWN" if integrated else "PASS"
        if required_wheels is not None and (len(wheels) > required_wheels or
                                            (not integrated and len(wheels) != required_wheels)):
            status = "FAIL"
        checks["wheel_count"] = dict(status=status, expected=required_wheels,
                                     detected=sorted(wheels), unresolved=integrated)
    return models, checks, wheels, integrated, missing
