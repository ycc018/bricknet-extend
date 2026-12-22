"""用 BrickNet 的 GLB 三角面生成四个斜视图及逐材质可见像素。"""

from functools import lru_cache
from pathlib import Path

import numpy as np
import pybullet as p
from bricknet.collision import data_dir


# 预览图的近似 sRGB。主色判断直接使用分割图中的 LDraw 材质编号。
RGB = {
    0: "202124", 1: "0058BA", 2: "00864A", 3: "00938F", 4: "CC1818", 5: "C870A0",
    6: "583927", 7: "B2B4AD", 8: "79776D", 9: "B4D2E3", 10: "48A43F", 11: "55A5AF",
    12: "FC8A70", 13: "F6A9BB", 14: "FFD500", 15: "FFF9F4", 19: "E4CD9E", 22: "81007B",
    25: "FF800D", 26: "923978", 27: "BBE90B", 28: "958A73", 36: "E74B48", 38: "FF9A38",
    40: "8B7E76", 46: "FFE86D", 47: "C9DFE9", 57: "F89035", 60: "B59C6B", 70: "693B27",
    71: "B9BBBF", 72: "6C6E71", 80: "BDC1C4", 87: "666A6D", 135: "ABADAF",
    179: "A9ACAF", 256: "242428", 272: "12365A", 288: "164632", 320: "861B1B",
    383: "D5D9DB", 494: "C2C4C6",
}
VIEWS = {"xp_zp": (1, -0.75, 1), "xm_zp": (-1, -0.75, 1),
         "xm_zm": (-1, -0.75, -1), "xp_zm": (1, -0.75, -1)}


@lru_cache(maxsize=256)
def mesh(path):
    import trimesh

    # BrickNet 的零件文件是平铺网格。GLB 转 LDraw 时反射 Z 并反转面绕序。
    scene = trimesh.load_scene(path, process=False)
    return [(int(m.visual.material.name.removeprefix("color_")), m.vertices * [1, 1, -1],
             m.vertex_normals * [1, 1, -1], m.faces[:, ::-1].ravel().tolist()) for m in scene.geometry.values()]


def render(g, models, views_dir):
    from PIL import Image

    client = p.connect(p.DIRECT)
    try:
        bounds, surfaces = [], []
        for i, (stem, pose, color) in enumerate(zip(models, g.transforms, g.colors, strict=True)):
            for material, vertices, normals, indices in mesh(data_dir() / "glb" / f"{stem}.glb"):
                code = color if material == 16 else material
                xyz = vertices @ pose[:3, :3].T + pose[:3, 3]
                bounds.extend([xyz.min(0), xyz.max(0)])
                # 未知材质用洋红标记，报告中单列，不按洋红判色或接受图文评分。
                rgb = [v / 255 for v in bytes.fromhex(RGB.get(code, "FF00FF"))]
                shape = p.createVisualShape(p.GEOM_MESH, vertices=xyz.tolist(), indices=indices,
                                            normals=(normals @ pose[:3, :3].T).tolist(),
                                            rgbaColor=rgb + [1], physicsClientId=client)
                obj = p.createMultiBody(baseVisualShapeIndex=shape, physicsClientId=client)
                surfaces.append((obj, i, code))

        lo, hi = np.min(bounds, axis=0), np.max(bounds, axis=0)
        center, radius = (lo + hi) / 2, np.linalg.norm(hi - lo) / 2
        projection = p.computeProjectionMatrixFOV(40, 1, 2 * radius, 5 * radius)
        if views_dir is not None:
            views_dir = Path(views_dir)
            views_dir.mkdir(parents=True, exist_ok=True)
        images, views = [], []
        for name, direction in VIEWS.items():
            eye = center + np.array(direction) * (3.2 * radius / np.linalg.norm(direction))
            view = p.computeViewMatrix(eye, center, [0, -1, 0])
            width, height, rgba, _, mask = p.getCameraImage(
                320, 320, view, projection, renderer=p.ER_TINY_RENDERER, lightDirection=[1, -3, 2],
                lightAmbientCoeff=0.54, lightDiffuseCoeff=0.5, lightSpecularCoeff=0.12, physicsClientId=client)
            # Some Windows PyBullet wheels return flat tuples instead of NumPy arrays.
            rgba = np.asarray(rgba, dtype=np.uint8).reshape(height, width, 4)
            mask = np.asarray(mask, dtype=np.int32).reshape(height, width)
            image = Image.fromarray(rgba[:, :, :3])
            counts = np.bincount(mask[mask >= 0], minlength=len(surfaces))
            visible = [(i, code, int(counts[obj])) for obj, i, code in surfaces if counts[obj]]
            detail = dict(view=name, visible_pixels=int(counts.sum()), part_ids=sorted({i for i, _, _ in visible}))
            if views_dir is not None:
                file = views_dir / f"{name}.png"
                image.save(file)
                detail["image"] = file.relative_to(views_dir.parent).as_posix()
            images.append(image)
            views.append((detail, visible))
        return images, views
    finally:
        p.disconnect(client)
