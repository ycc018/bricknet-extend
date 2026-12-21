import tempfile
import unittest
from pathlib import Path

from decision import mechanical_viewer as viewer


class MechanicalViewerTests(unittest.TestCase):
    def test_global_and_relative_mesh_indices(self):
        data = viewer.collision_mesh("30028b")
        self.assertEqual(data["hulls"], 32)
        self.assertGreater(len(data["faces"]), 500)
        self.assertEqual(len(data["vertices"]), 345)
        indices = {i for f in data["faces"] for i in f}
        self.assertLess(max(indices), len(data["vertices"]))
        self.assertGreaterEqual(min(indices), 0)

    def test_missing_probe_file(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(FileNotFoundError):
                viewer.model_data(Path(root))
