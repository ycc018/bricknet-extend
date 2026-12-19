import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bricknet as bn

from verifier import DEFAULT_CONFIG, verify


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests" / "models"
ROUND = (ROOT / "axis-review/round-round.ldr").read_text()
CROSS = (ROOT / "axis-review/round-cross.ldr").read_text()


class VerifierTests(unittest.TestCase):
    def test_two_supports_one_joint(self):
        r = verify(ROUND)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["bodies"], [[0, 1, 2], [3, 4, 5]])
        joint, = r["joints"]
        self.assertEqual(len(joint["edges"]), 2)
        self.assertEqual(joint["moving"], [3, 4, 5])
        self.assertEqual(joint["rotation"]["samples"], 181)
        for side in ("negative", "positive"):
            stop = joint["axial"][side]
            self.assertLess(stop["stop_at_ldu"], stop["loss_at_ldu"])

    def test_lock_has_fixed_path_and_no_motion_claim(self):
        r = verify(CROSS)
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["checks"]["static_collision"]["status"], "PASS")
        joint, = r["joints"]
        self.assertEqual(joint["fixed_path"], [1, 0, 2, 3])
        self.assertEqual(joint["reason"], "AXIS_LOCKED")
        self.assertEqual(joint["rotation"]["status"], "SKIPPED")

    def test_tree_root_invariance(self):
        for text, expected in [(ROUND, "PASS"), (CROSS, "FAIL")]:
            graph = bn.parse_ldr(text)
            for root in range(6):
                with self.subTest(root=root, expected=expected):
                    tree = bn.sample_tree(graph, method="bfs", seed=root)
                    parsed = bn.parse_sample(bn.serialize_tree(tree))
                    self.assertIsNone(parsed.error)
                    r = verify(bn.graph_to_ldr(bn.tree_to_graph(parsed.tree)))
                    self.assertEqual(len(r["connections"]), 8)
                    self.assertEqual(r["status"], expected)
                    self.assertEqual(r["joints"][0]["constraint_status"], expected)

    def test_lost_bush(self):
        r = verify((MODELS / "missing-bush.ldr").read_text())
        self.assertEqual(r["status"], "FAIL")
        j, = r["joints"]
        self.assertEqual(j["rotation"]["status"], "PASS")
        self.assertEqual(j["axial"]["negative"]["reason"], "SUPPORT_LOST")
        self.assertEqual(j["axial"]["positive"]["status"], "PASS")

    def test_collision_only_partway_through_rotation(self):
        self.assertEqual(verify((MODELS / "arm-clear.ldr").read_text())["status"], "PASS")
        r = verify((MODELS / "arm-blocked.ldr").read_text())
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["checks"]["static_collision"]["status"], "PASS")
        j, = r["joints"]
        self.assertEqual(j["status"], "FAIL")
        self.assertEqual(j["rotation"]["parts"], [5, 0])
        self.assertEqual(j["rotation"]["last_clear_deg"], 96)
        self.assertEqual(j["rotation"]["first_blocked_deg"], 98)
        self.assertEqual(j["axial"]["status"], "PASS")

    def test_offset_support(self):
        r = verify(ROUND.replace("14 0 -24 10", "14 1 -24 10"))
        joint, = r["joints"]
        self.assertEqual(joint["reason"], "AXIS_MISALIGNED")
        self.assertAlmostEqual(joint["offset_ldu"], 1)

    def test_independent_axles(self):
        text = (MODELS / "two-axles.ldr").read_text()
        r = verify(text, required_wheels=4)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual([j["wheels"] for j in r["joints"]], [[4, 5], [9, 10]])
        self.assertEqual(verify(text, required_wheels=3)["checks"]["wheel_count"]["status"], "FAIL")
        locked = verify(text.replace("3700.dat", "32064b.dat", 1), required_wheels=4)
        self.assertEqual(locked["status"], "FAIL")
        self.assertEqual(locked["joints"][0]["reason"], "AXIS_LOCKED")
        self.assertEqual(locked["joints"][1]["status"], "PASS")

    def test_clip_is_not_proof_of_retention(self):
        # 从候选 3 的轮架、轮毂、轮胎截取一个轮位。
        text = """1 71 0 16 80 1 0 0 0 1 0 0 0 1 4600.dat
1 4 30 21 80 0 0 -1 -0.707107 -0.707107 0 -0.707107 0.707107 0 4624.dat
1 0 30 21 80 0 0 1 0.707107 -0.707107 0 0.707107 0.707107 0 3641.dat"""
        r = verify(text, required_wheels=1)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["checks"]["wheel_count"]["detected"], [1])
        j, = r["joints"]
        self.assertEqual(j["reason"], "UNRESOLVED_CONNECTION")
        self.assertEqual(j["rotation"]["status"], "PASS")
        self.assertEqual(j["axial"]["status"], "UNKNOWN")

    def test_duplicate_and_disconnected_parts(self):
        r = verify(ROUND + "\n" + ROUND.splitlines()[0])
        self.assertEqual(r["checks"]["duplicates"]["pairs"], [[0, 6]])
        self.assertEqual(r["checks"]["static_collision"]["status"], "FAIL")
        r = verify(ROUND + "\n1 4 500 0 0 1 0 0 0 1 0 0 0 1 3022.dat")
        self.assertEqual(r["checks"]["connectivity"]["status"], "FAIL")
        self.assertEqual(r["joints"][0]["status"], "PASS")

    def test_missing_meshes(self):
        with tempfile.TemporaryDirectory() as folder, patch("verifier.topology.data_dir", return_value=Path(folder)):
            r = verify(ROUND)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["checks"]["static_collision"]["missing_meshes"], list(range(6)))
        self.assertEqual(r["joints"][0]["rotation"]["reason"], "MISSING_MESH")

    def test_input_errors(self):
        self.assertEqual(verify("")["status"], "FAIL")
        self.assertEqual(verify("1 0")["checks"]["parse"]["line"], 1)
        self.assertEqual(verify(ROUND.replace("3022.dat", "unknown.dat"))["status"], "UNKNOWN")
        self.assertEqual(verify(ROUND.replace("1 7 0", "1 7 nan"))["status"], "FAIL")

    def test_parameters_change_measurements(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            cfg = DEFAULT_CONFIG.read_text(encoding="utf-8")
            path.write_text(cfg.replace("rotation_step_deg: 2.0", "rotation_step_deg: 5.0"), encoding="utf-8")
            self.assertEqual(verify(ROUND, config=path)["joints"][0]["rotation"]["samples"], 73)
            path.write_text(cfg.replace("motion_tolerance_ldu: 1.0", "motion_tolerance_ldu: 0.1"), encoding="utf-8")
            self.assertEqual(verify(ROUND, config=path)["joints"][0]["rotation"]["first_blocked_deg"], 8)
