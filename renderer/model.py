"""解析与验证器相同的平铺装配，复用上游子模块的型号和别名表。"""

import json
import lzma
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
from bricknet_render import render as br


CATALOG = Path(__file__).resolve().parents[1] / "BrickNet/src/bricknet/_data" / os.environ.get("BRICKNET_CATALOG", "v1")


def placements(path, glb_dir):
    text = path.read_text(encoding="utf-8-sig")
    # 上游渲染库会略过不认识的行，展示最终模型时不能静默漏件。
    for number, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "0" and (len(fields) == 1 or fields[1].upper() not in {"FILE", "NOFILE"}):
            continue
        if (fields[0] != "1" or len(fields) != 15 or "/" in fields[-1] or "\\" in fields[-1]
                or Path(fields[-1]).suffix.lower() not in ("", ".dat")):
            raise ValueError(f"{path} 第 {number} 行不符合平铺零件记录格式")
    parts = br.raw_ldraw_placements(text)
    if not parts:
        raise ValueError(f"{path} 没有零件记录")

    rows = json.loads(lzma.decompress((CATALOG / "part_aliases.json.xz").read_bytes()))["rows"]
    aliases = {row["src"]: row for row in rows}
    for i, item in enumerate(parts):
        transform = item.matrix
        stem = item.stem
        if stem in aliases:
            alias = aliases[stem]
            values = np.asarray(alias["final_matrix_3x4"])
            wrapper = np.eye(4)
            wrapper[:3, 3] = values[:3]
            wrapper[:3, :3] = values[3:].reshape(3, 3)
            transform = transform @ wrapper
            stem = alias["dst"]
        rotation = transform[:3, :3]
        if (not np.isfinite(transform).all() or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4)
                or np.linalg.det(rotation) < 0):
            raise ValueError(f"零件 {i} ({item.stem}) 的位姿无效或包含镜像")
        u, _, vt = np.linalg.svd(rotation)
        transform[:3, :3] = u @ vt
        if not (glb_dir / f"{stem}.glb").is_file():
            raise FileNotFoundError(f"零件 {i} ({item.stem}) 缺少网格 {glb_dir / (stem + '.glb')}")
        parts[i] = replace(item, stem=stem, matrix=transform)
    return parts


def load_model(options, parts):
    names = json.loads((CATALOG / "part_names.json").read_text(encoding="utf-8"))

    def material(slot):
        # LDraw 常把胎面标为普通黑色。按型号区分轮胎、黑色轮毂和车身。
        name = names[slot.placement.stem]
        if slot.material == "SOLID-BLACK" and (name.startswith("tyre ") or name.endswith(" tyre")):
            return "RUBBER-BLACK"
        return slot.material

    objects, points = br.load_model_objects(options, parts, map_material=material)
    br.build_materials(options, objects)
    for obj in objects:
        bevel = obj.modifiers.new("Edge highlights", "BEVEL")
        bevel.width = 0.3  # 原始 GLB 网格单位为 LDU
        bevel.segments = 3
        bevel.angle_limit = 0.55
        bevel.harden_normals = True
    # 库返回 Y 向上的取景点。按相同的变换还原到 Blender 的世界坐标。
    return objects, points @ br.Y_TO_Z[:3, :3].T
