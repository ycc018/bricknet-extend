"""用已有改装实验和本机碰撞体生成离线的三维对照页面。"""
import argparse
from functools import lru_cache
import html
import json
from pathlib import Path

import bricknet as bn
from bricknet.collision import data_dir
import numpy as np
from scipy.spatial import ConvexHull


@lru_cache(maxsize=64)
def collision_mesh(stem):
    """同一个 OBJ 的多个凸体可共享全局索引，也可使用相对当前顶点数的负索引。"""
    if stem not in bn.load_catalog().stem_to_id:
        raise ValueError("未知型号")
    mesh = data_dir() / "cvx" / (stem + ".cvx.obj")
    vertices, hulls = [], []
    for line in mesh.read_text(encoding="utf-8").splitlines():
        if line.startswith("o "):
            hulls.append(set())
        elif line.startswith("v "):
            vertices.append(list(map(float, line.split()[1:4])))
        elif line.startswith("f "):
            for spec in line.split()[1:]:
                ref = int(spec.split("/")[0])
                if ref == 0 or abs(ref) > len(vertices) or not hulls:
                    raise ValueError("OBJ 索引或分组不合法")
                hulls[-1].add(ref-1 if ref > 0 else len(vertices)+ref)
    xyz = np.array(vertices)
    triangles = []
    for group in hulls:
        idx = np.array(sorted(group), dtype=int)
        points = xyz[idx]
        faces = idx[ConvexHull(points).simplices]
        a, b, c = xyz[faces].transpose(1, 0, 2)
        inward = (np.cross(b-a, c-a) * (a-points.mean(axis=0))).sum(axis=1) < 0
        faces[inward] = faces[inward][:, [0, 2, 1]]
        triangles.extend(faces.tolist())
    return dict(vertices=xyz.round(5).tolist(), faces=triangles, hulls=len(hulls))


def model_data(directory):
    reports = json.loads((directory / "examples.json").read_text(encoding="utf-8"))
    versions, meshes = {}, {}
    for key, d in sorted(reports.items()):
        if not key or not all(c.isascii() and (c.isalnum() or c == "-") for c in key):
            raise ValueError("非法的改装版本名")
        lines = (directory / (key+".ldr")).read_text(encoding="utf-8").splitlines()
        parsed = bn.parse_sample((directory / (key+".path")).read_text(encoding="utf-8"))
        if parsed.error or bn.graph_to_ldr(bn.tree_to_graph(parsed.tree)).splitlines() != lines:
            raise ValueError("装配序列和模型不一致")
        parts = []
        for i, (line, stem) in enumerate(zip(lines, d["parts"], strict=True)):
            raw = line.split()
            if raw[-1] != stem+".dat":
                raise ValueError("零件序号不一致")
            meshes[stem] = collision_mesh(stem)
            parts.append(dict(stem=stem, pose=list(map(float, raw[2:14])),
                              parent=parsed.tree.edges[i-1].parent if i else None))
        versions[key] = {k: d[k] for k in ("pairs", "tight_pairs", "moved", "prefix", "screen",
                                           "min_gap_ldu", "faults", "wheels", "supports",
                                           "rotation_pass", "mechanism", "lanes")}
        versions[key]["parts"] = parts
    return dict(versions=versions, meshes=meshes)


def render(directory, target, *, summary=None):
    """允许在实例文件夹内部或上层目录放置页面，链接保持相对路径。"""
    directory, target = directory.resolve(), target.resolve()
    prefix = directory.relative_to(target.parent).as_posix()
    if prefix == ".":
        prefix = ""
    else:
        prefix += "/"
    data = model_data(directory)
    raw = Path(__file__).with_name("mechanical_viewer.html").read_text(encoding="utf-8")
    block = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    link = '<a href="README.md">研究说明</a>' if summary else ""
    page = (raw.replace("__CAR_DATA__", block.replace("</", "<\\/"))
            .replace("__BASE_JS__", json.dumps(prefix, ensure_ascii=False).replace("</", "<\\/"))
            .replace("__BASE_HTML__", html.escape(prefix)).replace("__SUMMARY__", link))
    target.write_text(page, encoding="utf-8")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="运行 decision.mechanical_probes 后的输出目录")
    path = parser.parse_args().directory
    print(render(path, path/"index.html"))
