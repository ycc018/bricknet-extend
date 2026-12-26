"""Portable glTF for one flat assembly. Use exactly the same part poses as the verifier."""

from pathlib import Path
import json
import struct

SCALE = 0.0004  # LDraw units to metres


def vehicle_geometry(text, *, motion=None):
    import bricknet as bn
    from bricknet.collision import data_dir
    import numpy as np
    from verifier.topology import parse_model
    from verifier.views import RGB, mesh

    graph, parse = parse_model(text)
    if graph is None:
        raise ValueError(parse["reason"])
    catalog = bn.load_catalog()
    source = Path(data_dir()) / "glb"
    if not source.is_dir():
        raise FileNotFoundError("未安装展示网格库")
    # Convert the Y-down LDraw frame to Y-up glTF without changing handedness.
    basis = np.diag([1, -1, -1])
    doc = {
        "asset": {"version": "2.0", "generator": "BrickNet Extend"},
        "scene": 0,
        "scenes": [{"nodes": []}],
        "meshes": [],
        "nodes": [],
        "materials": [],
        "bufferViews": [],
        "accessors": [],
    }
    binary = bytearray()
    materials, shapes, primitives = {}, {}, {}
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)

    def accessor(name, array):
        idx = name == "indices"
        array = np.ascontiguousarray(array, dtype="<u4" if idx else "<f4")
        if not array.size or not np.isfinite(array).all():
            raise ValueError("展示网格缺少有效顶点")
        bv = len(doc["bufferViews"])
        view = dict(buffer=0, byteOffset=len(binary), byteLength=array.nbytes)
        if name in ("POSITION", "NORMAL", "indices"):
            view["target"] = 34963 if idx else 34962
        doc["bufferViews"].append(view)
        binary.extend(array.tobytes())
        acc = dict(
            name=name,
            bufferView=bv,
            componentType=5125 if idx else 5126,
            count=len(array),
            type="SCALAR" if idx or name == "time" else "VEC4" if name == "rotation" else "VEC3",
        )
        if name == "time":
            acc.update(min=[float(array.min())], max=[float(array.max())])
        if name == "POSITION":
            acc.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        doc["accessors"].append(acc)
        return len(doc["accessors"]) - 1

    def material(code):
        if code not in materials:
            rgb = RGB.get(code, "AAAAAA")

            def linear(v):
                return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

            values = [linear(v / 255) for v in bytes.fromhex(rgb)]
            materials[code] = len(doc["materials"])
            doc["materials"].append(
                dict(
                    name=f"LDraw {code}",
                    doubleSided=True,
                    pbrMetallicRoughness=dict(
                        baseColorFactor=values + [1], metallicFactor=0, roughnessFactor=0.34
                    ),
                    extras=dict(colorCode=int(code), rgb=rgb),
                )
            )
        return materials[code]

    for i, (pid, pose, paint) in enumerate(zip(graph.part_ids, graph.transforms, graph.colors, strict=True)):
        stem = str(catalog.id_to_stem[pid])
        if Path(stem).name != stem or "/" in stem or "\\" in stem:
            raise ValueError("展示网格名无效")
        key = stem, int(paint)
        if stem not in shapes:
            shapes[stem] = []
            for slot, vertices, normals, indices in mesh(source / f"{stem}.glb"):
                xyz = np.asarray(vertices) * SCALE
                attrs = dict(POSITION=accessor("POSITION", xyz), NORMAL=accessor("NORMAL", normals))
                shapes[stem].append((slot, xyz, attrs, accessor("indices", indices)))
            if not shapes[stem]:
                raise ValueError("空展示网格 " + stem)
        if key not in primitives:
            primitives[key] = len(doc["meshes"])
            parts = [
                dict(attributes=attrs, indices=idx, material=material(int(paint) if slot == 16 else slot))
                for slot, _, attrs, idx in shapes[stem]
            ]
            doc["meshes"].append(dict(name=stem, primitives=parts))
        transform = np.eye(4)
        transform[:3, :3] = basis @ pose[:3, :3]
        transform[:3, 3] = basis @ pose[:3, 3] * SCALE
        for _, xyz, _, _ in shapes[stem]:
            world = xyz @ transform[:3, :3].T + transform[:3, 3]
            lo = np.minimum(lo, world.min(axis=0))
            hi = np.maximum(hi, world.max(axis=0))
        doc["nodes"].append(
            dict(
                mesh=primitives[key],
                name=f"{i} · {stem}",
                matrix=transform.T.ravel().tolist(),
                extras=dict(index=i, part=stem, color=int(paint), label=catalog.id_to_name[pid]),
            )
        )
        doc["scenes"][0]["nodes"].append(i)
    center = (lo + hi) / 2
    center[1] = lo[1]
    for node in doc["nodes"]:
        node["matrix"][12:15] = (np.array(node["matrix"][12:15]) - center).tolist()
    doc["extras"] = dict(dimensions=(hi - lo).tolist(), center=center.tolist())
    if motion:
        _animate(doc, motion, accessor, basis, center)
    doc["buffers"] = [dict(byteLength=len(binary))]
    header = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(header) + len(binary))
        + struct.pack("<I4s", len(header), b"JSON")
        + header
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def _animate(doc, motion, accessor, basis, center):
    """Apply measured world-space poses to one glTF parent per rigid group."""
    import numpy as np
    from scipy.spatial.transform import Rotation

    groups, frames = motion["groups"], motion["frames"]
    ids = [i for group in groups for i in group["parts"]]
    if (
        not 2 <= len(frames) <= 61
        or any(type(i) is not int for i in ids)
        or sorted(ids) != list(range(len(doc["nodes"])))
        or any(not g["parts"] for g in groups)
    ):
        raise ValueError("推行记录与模型零件不一致")
    times = np.array([f["t"] for f in frames], dtype=np.float32)
    poses = np.array([f["poses"] for f in frames], dtype=float)
    if (
        poses.shape != (len(frames), len(groups), 7)
        or not np.isfinite(poses).all()
        or times[0] != 0
        or times[-1] > 3600
        or not np.all(np.diff(times) > 0)
        or not np.allclose(np.linalg.norm(poses[:, :, 3:], axis=2), 1, atol=1e-5)
    ):
        raise ValueError("推行记录的时间或位姿无效")
    time_index = accessor("time", times)
    channels, samplers = [], []
    roots = doc["scenes"][0]["nodes"] = []
    for i, group in enumerate(groups):
        origin = np.array(group["origin"], dtype=float)
        if origin.shape != (3,) or not np.isfinite(origin).all():
            raise ValueError("推行记录的质心无效")
        origin = basis @ origin * SCALE - center
        dest = poses[:, i, :3] @ basis.T * SCALE - center
        rotations = Rotation.from_matrix(basis @ Rotation.from_quat(poses[:, i, 3:]).as_matrix() @ basis.T)
        pos = dest - rotations.apply(origin)
        quats = rotations.as_quat()
        for j in range(1, len(quats)):
            if quats[j] @ quats[j - 1] < 0:
                quats[j] *= -1
        root = len(doc["nodes"])
        roots.append(root)
        doc["nodes"].append(
            dict(
                name="Chassis" if i == 0 else f"Axle {i}",
                children=group["parts"],
                translation=pos[0].tolist(),
                rotation=quats[0].tolist(),
            )
        )
        for path, values in [("translation", pos), ("rotation", quats)]:
            channels.append(dict(sampler=len(samplers), target=dict(node=root, path=path)))
            samplers.append(dict(input=time_index, output=accessor(path, values), interpolation="LINEAR"))
    doc["animations"] = [dict(name="PyBullet roll", channels=channels, samplers=samplers)]
