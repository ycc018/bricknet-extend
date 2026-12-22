"""用渲染环境的 GLB 三角面交叉检查 50 份报告。共同内部点只作几何旁证。"""

import csv
import json
from functools import cache
from itertools import combinations
from pathlib import Path

import numpy as np
from bricknet_render.render import part_mesh_template, raw_points_from_imported_object
from mathutils import Vector
from mathutils.bvhtree import BVHTree


RAYS = [Vector(np.roll([s, s * 0.167, -s * 0.319], axis)).normalized()
        for axis in range(3) for s in (-1, 1)]


@cache
def mesh(stem):
    objects = part_mesh_template(Path(".bricknet-data/glb", stem + ".glb").resolve()).objects
    points, faces = [], []
    for obj in objects:
        offset = len(points)
        # 转回 LDraw 坐标，反射 Z 的同时翻转面绕序，保持法线朝外。
        points.extend(raw_points_from_imported_object(obj) * [1, 1, -1])
        faces.extend([offset + v for v in reversed(face.vertices)] for face in obj.data.loop_triangles)
    return np.asarray(points), faces


def placed(fields):
    # 本批平铺装配均为目录中的原始型号，无别名。与 BrickNet 一样正交化位姿。
    stem = fields[14].removesuffix(".dat")
    vertices, faces = mesh(stem)
    pose = np.array(fields[2:14], dtype=float)
    u, _, vt = np.linalg.svd(pose[3:].reshape(3, 3))
    xyz = vertices @ (u @ vt).T + pose[:3]
    tree = BVHTree.FromPolygons(xyz.tolist(), faces, all_triangles=True)
    return tree, xyz.min(0), xyz.max(0), stem


def interior(tree, point, margin):
    nearest, normal, _, distance = tree.find_nearest(point)
    if distance <= margin or (nearest - point).dot(normal) <= 0:
        return 0
    for direction in RAYS:
        _, normal, _, _ = tree.ray_cast(point, direction)
        if normal is None or normal.dot(direction) <= 0:
            return 0
    return distance


def audit(folder, writer):
    parts = [placed(line.split()) for line in (folder / "model.ldr").read_text().splitlines()]
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    static = next(row for row in report["results"] if row["check"] == "static_collision")
    flagged = {tuple(e["part_ids"]): e for e in static["evidence"]}
    for i, j in combinations(range(len(parts)), 2):
        a, b = parts[i], parts[j]
        evidence = flagged.get((i, j), {})
        best, point = 0, []
        seed = [int(folder.name), i, j]
        # 首轮筛查全部候选对。仅对缺少旁证的报告条目加密，最后再单独寻找浅重叠。
        for start, budget, margin in ((0, 8192, 0.2501), (8192, 131072, 0.2501), (0, 524288, 0.1001)):
            lo, hi = np.maximum(a[1], b[1]) + margin, np.minimum(a[2], b[2]) - margin
            if not start:
                rng = np.random.default_rng(seed)
            if np.all(lo < hi):
                for xyz in rng.uniform(lo, hi, (budget - start, 3)):
                    p = Vector(xyz)
                    d = interior(a[0], p, margin)
                    if d > best:
                        clearance = min(d, interior(b[0], p, margin))
                        if clearance > best:
                            best, point = clearance, list(p)
                            if best > 0.5001:
                                break
            if best or not evidence:
                break
        if evidence or point:
            writer.writerow([folder.name, i, j, a[3], b[3], evidence.get("code"), evidence.get("category"),
                             evidence.get("penetration_ldu"), evidence.get("tolerance_ldu"), budget,
                             best if point else None, point if point else None])


if __name__ == "__main__":
    root = Path("output/phase1-50/reports")
    with (root / "surface.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "i", "j", "model_i", "model_j", "code", "category", "penetration_ldu",
                         "tolerance_ldu", "sample_budget", "clearance_ldu", "point_ldu"])
        for model in sorted(Path(__file__).with_name("generated50").glob("*.ldr")):
            audit(root / model.stem, writer)
