"""从仓库根目录，用独立渲染环境运行 python -m unittest renderer.test_renderer。"""

import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from itertools import product
from pathlib import Path

import numpy as np

from .camera import DIRECTIONS, frame


class CameraTests(unittest.TestCase):
    def test_data_path_uses_installed_meshes_and_preserves_explicit_selection(self):
        from unittest.mock import patch
        from .__main__ import default_meshes

        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"BRICKNET_DATA": ""}):
            root = Path(folder) / "项目"
            local = root / ".bricknet-data" / "glb"
            shared = root.parent / "BrickNet" / "weights" / "glb"
            local.mkdir(parents=True)
            shared.mkdir(parents=True)
            (local / ".gitkeep").touch()
            (shared / "3001.glb").write_bytes(b"glTF")
            self.assertEqual(default_meshes(root), shared)
            (local / "3001.glb").write_bytes(b"glTF")
            self.assertEqual(default_meshes(root), local)
            with patch.dict("os.environ", {"BRICKNET_DATA": str(root / "专用")}):
                self.assertEqual(default_meshes(root), root / "专用" / "glb")

    def test_six_views_fit_translated_and_elongated_models(self):
        corners = np.array(list(product([-1, 1], repeat=3)))
        for size in [(30, 1, 2), (1, 80, 1), (2, 1, 200)]:
            points = corners * size + [715, -1000, 49]
            for view in DIRECTIONS:
                with self.subTest(size=size, view=view):
                    pose, width = frame(points, view, 4 / 3)
                    local = (points - pose[:3, 3]) @ pose[:3, :3]
                    self.assertTrue((local[:, 2] < 0).all())
                    if view == "perspective":
                        width = -local[:, 2] * 36 / 60
                    normalized = np.abs(local[:, :2]) * [2, 8 / 3] / np.asarray(width).reshape(-1, 1)
                    self.assertAlmostEqual(normalized.max(), 1 / 1.15)

    def test_top_points_forward_and_side_views_are_opposite(self):
        points = np.array([[0, 0, 0], [5, 6, 7]])
        top, left, right = [frame(points, view, 4 / 3)[0] for view in ("top", "left", "right")]
        np.testing.assert_allclose(top[:3, 1], [1, 0, 0])
        np.testing.assert_allclose(left[:3, 0], -right[:3, 0])
        np.testing.assert_allclose(right[:3, 1], [0, 0, 1])


@unittest.skipUnless(find_spec("bpy") and find_spec("bricknet_render"), "需要 Blender 渲染环境")
class RenderTests(unittest.TestCase):
    def test_alias_offset_follows_part_rotation(self):
        from .model import placements

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "别名测试.ldr"
            path.write_text("0 sample\n1 4 5 6 7 0 0 -1 0 1 0 1 0 0 10177.dat", encoding="utf-8-sig")
            (root / "10177b.glb").touch()
            part, = placements(path, root)
            self.assertEqual((part.stem, part.color), ("10177b", 4))
            np.testing.assert_allclose(part.matrix[:3, 3], [3.75, 6, 7])

    def test_reject_incomplete_or_invalid_input(self):
        from .model import placements

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "model.ldr"
            valid = "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat"
            for text in ("0 empty", valid + "\n1 4", "0 FILE car.ldr\n" + valid, valid + "\n2 4",
                         valid.replace("3001.dat", "3001.txt"), valid.replace("0 1 3001", "0 -1 3001")):
                with self.subTest(text=text), self.assertRaises(ValueError):
                    path.write_text(text)
                    placements(path, root)
            path.write_text(valid)
            with self.assertRaisesRegex(FileNotFoundError, "3001.glb"):
                placements(path, root)

    def test_cli_exports_six_views_and_editable_scene(self):
        import bpy

        model = Path("tests/models/two-axles-tyres.ldr")
        before = model.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "透明 六视图"
            subprocess.run([sys.executable, "-B", "-m", "renderer", str(model), "--quality", "preview",
                            "--background", "transparent", "--output", str(output)], check=True)
            self.assertEqual(model.read_bytes(), before)
            self.assertEqual({p.stem for p in output.glob("*.png")}, set(DIRECTIONS))
            bpy.ops.wm.open_mainfile(filepath=str(output / "model.blend"))
            scene = bpy.context.scene
            self.assertEqual(scene.camera.name, "perspective")
            self.assertEqual({obj.name for obj in scene.objects if obj.type == "CAMERA"}, set(DIRECTIONS))
            meshes = [obj for obj in scene.objects if obj.type == "MESH"]
            self.assertEqual(len(meshes), 15)
            self.assertEqual(sum(obj.active_material.name == "RUBBER-BLACK" for obj in meshes), 4)
            for name in DIRECTIONS:
                image = bpy.data.images.load(str(output / f"{name}.png"))
                self.assertEqual(tuple(image.size), (800, 600))
                rgba = np.empty(800 * 600 * 4, dtype=np.float32)
                image.pixels.foreach_get(rgba)
                alpha = rgba.reshape(600, 800, 4)[:, :, 3]
                self.assertEqual(alpha.max(), 1)
                self.assertFalse(alpha[[0, -1]].any() or alpha[:, [0, -1]].any())
                bpy.data.images.remove(image)
