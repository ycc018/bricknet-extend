import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bricknet as bn
from scipy.spatial.transform import Rotation

from verifier import DEFAULT_CONFIG, verify


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests" / "models"
ROUND = (ROOT / "axis-review/round-round.ldr").read_text()
CROSS = (ROOT / "axis-review/round-cross.ldr").read_text()
CLIP = (MODELS / "wheel-clip.ldr").read_text()
WHEELS = (MODELS / "two-axles.ldr").read_text()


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

    def test_axial_bracket_after_global_rotation(self):
        g = bn.parse_ldr(ROUND)
        g.transforms[:, :3, :] = Rotation.from_euler("x", 40, degrees=True).as_matrix() @ g.transforms[:, :3, :]
        for text in (ROUND, bn.graph_to_ldr(g)):
            r = verify(text)
            self.assertEqual(r["status"], "PASS")
            stop = r["joints"][0]["axial"]["positive"]
            self.assertAlmostEqual(stop["last_clear_ldu"], 4)
            self.assertGreater(stop["stop_at_ldu"], 4)
            self.assertLessEqual(stop["stop_at_ldu"], 4.01)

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
        self.assertNotIn("axial_play_ldu", j["axial"])

    def test_initial_interference(self):
        g = bn.parse_ldr((MODELS / "arm-blocked.ldr").read_text())
        g.transforms[3:, :3, :3] = Rotation.from_euler("z", 180, degrees=True).as_matrix() @ g.transforms[3:, :3, :3]
        r = verify(bn.graph_to_ldr(g))
        self.assertEqual(r["status"], "FAIL")
        j, = r["joints"]
        self.assertEqual(j["rotation"]["reason"], "INITIAL_INTERFERENCE")
        self.assertEqual(j["rotation"]["first_blocked_deg"], 0)
        self.assertIsNone(j["rotation"]["last_clear_deg"])
        self.assertEqual(j["axial"]["status"], "SKIPPED")
        hit = next(h for h in r["checks"]["static_collision"]["collisions"] if h["parts"] == [0, 5])
        self.assertEqual(hit["models"], ["3020", "60483"])
        self.assertFalse(hit["same_body"])
        self.assertEqual(hit["edges"], [])

    def test_collision_only_partway_through_rotation(self):
        self.assertEqual(verify((MODELS / "arm-clear.ldr").read_text())["status"], "PASS")
        r = verify((MODELS / "arm-blocked.ldr").read_text())
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["checks"]["static_collision"]["status"], "PASS")
        j, = r["joints"]
        self.assertEqual(j["status"], "FAIL")
        self.assertEqual(j["rotation"]["parts"], [5, 0])
        self.assertEqual(j["rotation"]["reason"], "ROTATION_BLOCKED")
        self.assertEqual(j["rotation"]["last_clear_deg"], 96)
        self.assertEqual(j["rotation"]["first_blocked_deg"], 98)
        self.assertEqual(j["axial"]["status"], "PASS")

    def test_offset_support(self):
        r = verify(ROUND.replace("14 0 -24 10", "14 1 -24 10"))
        joint, = r["joints"]
        self.assertEqual(joint["reason"], "AXIS_MISALIGNED")
        self.assertAlmostEqual(joint["offset_ldu"], 1)

    def test_cross_fit_before_rigid_merge(self):
        text = WHEELS
        for axis, metric, expected in (("x", "angle_error_deg", 4), ("z", "twist_error_deg", 4),
                                       (None, "offset_ldu", 0.75)):
            with self.subTest(metric=metric):
                g = bn.parse_ldr(text)
                if axis:
                    g.transforms[5, :3, :3] = Rotation.from_euler(axis, 4, degrees=True).as_matrix()
                else:
                    g.transforms[5, 0, 3] += 0.75
                r = verify(bn.graph_to_ldr(g), required_wheels=4)
                self.assertEqual(r["status"], "FAIL")
                idx, = r["checks"]["fixed_fit"]["invalid_edges"]
                self.assertAlmostEqual(r["connections"][idx][metric], expected, places=4)
                self.assertIn([5], r["bodies"])
                self.assertEqual(r["joints"][0]["reason"], "CROSS_MISALIGNED")
                self.assertEqual(r["joints"][1]["status"], "PASS")
        g = bn.parse_ldr(text)
        g.transforms[5, :3, :3] = Rotation.from_euler("z", 90, degrees=True).as_matrix()
        self.assertEqual(verify(bn.graph_to_ldr(g))["status"], "PASS")

    def test_shallow_cross_is_not_fixed(self):
        for sign, part in [("", 5), ("-", 4)]:
            text = WHEELS.replace(f"-40 -14 {sign}31 ", f"-40 -14 {sign}58.5 ")
            r = verify(text, required_wheels=4)
            self.assertEqual(r["status"], "UNKNOWN")
            idx, = r["checks"]["fixed_fit"]["shallow_edges"]
            edge = r["connections"][idx]
            self.assertEqual(edge["kind"], "unknown")
            self.assertAlmostEqual(edge["engagement_ldu"], 1)
            self.assertAlmostEqual(edge["engagement_ratio"], 0.05)
            self.assertIn([part], r["bodies"])
            self.assertEqual(r["joints"][0]["reason"], "CROSS_SHALLOW")
            self.assertEqual(r["joints"][0]["rotation"]["status"], "SKIPPED")
            self.assertEqual(r["joints"][1]["status"], "PASS")

    def test_cross_engagement_limits(self):
        for z, expected in [(49.5, "PASS"), (50, "UNKNOWN")]:
            r = verify(WHEELS.replace("-40 -14 31 ", f"-40 -14 {z} "))
            self.assertEqual(r["checks"]["fixed_fit"]["status"], expected)
        # 短轴套长 10 LDU，单独提高绝对下限，验证两个条件都生效。
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            cfg = DEFAULT_CONFIG.read_text(encoding="utf-8")
            path.write_text(cfg.replace("min_cross_engagement_ldu: 4.0", "min_cross_engagement_ldu: 9.0"),
                            encoding="utf-8")
            result = verify(ROUND.replace("14 26 ", "14 35 "), config=path)
            idx, = result["checks"]["fixed_fit"]["shallow_edges"]
            self.assertAlmostEqual(result["connections"][idx]["engagement_ratio"], 0.75)
            path.write_text(cfg.replace("min_cross_engagement_ratio: 0.5", "min_cross_engagement_ratio: 1.1"),
                            encoding="utf-8")
            with self.assertRaises(ValueError):
                verify(ROUND, config=path)

    def test_axial_play_is_measured_at_contact(self):
        for z, expected, status in [(31, 2, "PASS"), (38, 9, "UNKNOWN")]:
            g = bn.parse_ldr(WHEELS.replace("-40 -14 31 ", f"-40 -14 {z} "))
            for angle in (0, 40):
                with self.subTest(z=z, angle=angle):
                    g.transforms[:, :3, :] = Rotation.from_euler("x", angle, degrees=True).as_matrix() @ g.transforms[:, :3, :]
                    r = verify(bn.graph_to_ldr(g), required_wheels=4)
                    self.assertEqual(r["checks"]["fixed_fit"]["status"], "PASS")
                    self.assertEqual(r["status"], status)
                    axial = r["joints"][0]["axial"]
                    self.assertAlmostEqual(axial["axial_play_ldu"], expected, delta=0.02)
                    low, high = axial["play_interval_ldu"]
                    self.assertLessEqual(high - low, 0.02)
                    self.assertEqual(r["joints"][1]["status"], "PASS")
                    if z == 38:
                        self.assertEqual(axial["reason"], "EXCESSIVE_AXIAL_PLAY")

    def test_play_limit_and_config_override(self):
        text = WHEELS.replace("-40 -14 31 ", "-40 -14 34 ")
        r = verify(text)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["joints"][0]["axial"]["reason"], "AXIAL_PLAY_AT_LIMIT")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            path.write_text("max_axial_play_ldu: 6", encoding="utf-8")
            self.assertEqual(verify(text, config=path)["status"], "PASS")
            path.write_text("max_axial_play: 6", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify(text, config=path)

    def test_independent_axles(self):
        text = WHEELS
        r = verify(text, required_wheels=4)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual([j["wheels"] for j in r["joints"]], [[4, 5], [9, 10]])
        self.assertEqual([j["module"] for j in r["joints"]], ["shared_axle", "shared_axle"])
        self.assertEqual(r["joints"][0]["shafts"], [3])
        self.assertEqual(r["joints"][0]["supports"], [1, 2])
        self.assertEqual(verify(text, required_wheels=3)["checks"]["wheel_count"]["status"], "FAIL")
        locked = verify(text.replace("3700.dat", "32064b.dat", 1), required_wheels=4)
        self.assertEqual(locked["status"], "FAIL")
        self.assertEqual(locked["joints"][0]["reason"], "AXIS_LOCKED")
        self.assertEqual(locked["joints"][1]["status"], "PASS")

    def test_auxiliary_hinge_is_diagnostic(self):
        text = WHEELS + """
1 7 0 -24 -10 1 0 0 0 1 0 0 0 1 3937.dat
1 7 0 -24 -10 1 0 0 0 1 0 0 0 1 3938.dat"""
        r = verify(text, required_wheels=4)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["checks"]["mechanism"]["scope"], "wheels")
        hinge, = [j for j in r["joints"] if not j["target"]]
        self.assertEqual(hinge["rotation"]["reason"], "ROTATION_BLOCKED")
        self.assertEqual([j["status"] for j in r["joints"] if j["target"]], ["PASS", "PASS"])

    def test_wheel_parts_and_integrated_wheels(self):
        pose = "1 0 0 0 0 1 0 0 0 1 0 0 0 1 "
        count = verify(pose + "3464c01.dat", required_wheels=1)["checks"]["wheel_count"]
        self.assertEqual(count["detected"], [0])
        self.assertEqual(count["status"], "PASS")
        for required in (None, 2):
            r = verify(pose + "122c02.dat", required_wheels=required)
            self.assertEqual(r["checks"]["wheel_count"]["identified_count"], 2)
            self.assertEqual(r["checks"]["wheel_count"]["status"], "PASS")
            self.assertEqual(r["checks"]["mechanism"]["status"], "UNKNOWN")
            self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(verify(pose + "122c04.dat", required_wheels=4)["status"], "FAIL")
        self.assertEqual(verify(pose + "2496.dat", required_wheels=2)["checks"]["wheel_count"]["paired"], [0])
        self.assertEqual(verify(pose + "3137c02.dat")["checks"]["wheel_count"]["unresolved"], [0])

    def test_clip_is_not_proof_of_retention(self):
        r = verify(CLIP, required_wheels=1)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["checks"]["wheel_count"]["detected"], [1])
        j, = r["joints"]
        self.assertEqual(j["reason"], "UNRESOLVED_CONNECTION")
        self.assertEqual(r["connections"][j["clip_edges"][0]]["kind"], "wheel_clip")
        self.assertEqual(j["rotation"]["status"], "PASS")
        self.assertEqual(j["axial"]["status"], "UNKNOWN")
        self.assertEqual(j["axial"]["reason"], "CLIP_RETENTION_UNVERIFIED")
        self.assertEqual(r["checks"]["clip_fit"]["status"], "PASS")
        fit = r["connections"][j["clip_edges"][0]]["clip_fit"]
        self.assertAlmostEqual(fit["overlap_ldu"], 10)
        self.assertAlmostEqual(fit["outer_margin_ldu"], 1)
        self.assertAlmostEqual(fit["pull"]["loss_at_ldu"], 11)
        self.assertGreater(fit["pull"]["rise_ldu"], 0.3)
        self.assertLess(fit["pull"]["rise_ldu"], r["config"]["motion_tolerance_ldu"])
        self.assertEqual(fit["pull"]["observation"], "DEPTH_RISE")
        self.assertLess(fit["pull"]["last_clear_ldu"], fit["pull"]["first_rise_ldu"])
        self.assertLess(fit["pull"]["first_rise_ldu"], fit["pull"]["loss_at_ldu"])

    def test_rigid_and_mated_overlap_use_different_limits(self):
        wall = "1 7 0 0 0 1 0 0 0 1 0 0 0 1 3024.dat\n1 7 19.25 0 0 1 0 0 0 1 0 0 0 1 3024.dat"
        hit, = verify(wall)["checks"]["static_collision"]["collisions"]
        self.assertEqual((hit["category"], hit["tolerance_ldu"]), ("rigid", 0.5))
        self.assertAlmostEqual(hit["excess_ldu"], 0.25)
        mounted = verify(CLIP)["checks"]["static_collision"]
        fit, = mounted["fit_overlaps"]
        self.assertEqual((fit["category"], fit["parts"]), ("wheel_tyre", [1, 2]))
        self.assertEqual(mounted["status"], "PASS")
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / "tight.yaml"
            cfg.write_text("fit_tolerance_ldu: 0.5", encoding="utf-8")
            hit, = verify(CLIP, config=cfg)["checks"]["static_collision"]["collisions"]
            self.assertEqual(hit["parts"], [1, 2])
            self.assertAlmostEqual(hit["depth_ldu"], fit["depth_ldu"])

    def test_rounded_axis_at_threshold(self):
        lines = ROUND.splitlines()
        for angle, status in [(1, "PASS"), (1.01, "FAIL")]:
            rotation = Rotation.from_euler("x", angle, degrees=True).as_matrix()
            part = lines[5].split()
            part[5:14] = [f"{v:.8f}" for v in rotation.flat]
            lines[5] = " ".join(part)
            r = verify("\n".join(lines))
            self.assertEqual(r["checks"]["fixed_fit"]["status"], status)

    def test_unseated_clip_with_and_without_hinge(self):
        for x, overlap in [(29, 9), (32, 9), (34, 7)]:
            with self.subTest(x=x):
                r = verify(CLIP.replace("30 21", f"{x} 21"), required_wheels=1)
                self.assertEqual(r["checks"]["static_collision"]["status"], "PASS")
                self.assertEqual(r["status"], "FAIL")
                idx, = r["checks"]["clip_fit"]["invalid_edges"]
                fit = r["connections"][idx]["clip_fit"]
                self.assertEqual(fit["reason"], "CLIP_NOT_SEATED")
                self.assertAlmostEqual(fit["overlap_ldu"], overlap)
                if x == 34:
                    self.assertEqual(r["joints"], [])
                else:
                    self.assertEqual(r["joints"][0]["axial"]["status"], "FAIL")

    def test_clip_pull_follows_pin_on_both_sides(self):
        text = CLIP + "\n1 4 -30 21 80 0 0 1 0 1 0 -1 0 0 4624.dat"
        g = bn.parse_ldr(text)
        g.transforms[:, :3, :] = Rotation.from_euler("z", 90, degrees=True).as_matrix() @ g.transforms[:, :3, :]
        r = verify(bn.graph_to_ldr(g), required_wheels=2)
        self.assertEqual(r["status"], "UNKNOWN")
        fits = [r["connections"][i]["clip_fit"] for i in r["checks"]["clip_fit"]["edges"]]
        self.assertEqual(sorted(round(f["pull"]["direction"][1]) for f in fits), [-1, 1])
        for fit in fits:
            self.assertAlmostEqual(fit["outer_margin_ldu"], 1)
            self.assertAlmostEqual(fit["pull"]["loss_at_ldu"], 11)

    def test_clip_overhang_tolerance(self):
        text = CLIP.replace("30 21", "31.5 21")
        self.assertEqual(verify(text)["checks"]["clip_fit"]["status"], "PASS")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            cfg = DEFAULT_CONFIG.read_text(encoding="utf-8")
            path.write_text(cfg.replace("clip_overhang_tolerance_ldu: 0.5",
                                        "clip_overhang_tolerance_ldu: 0.4"), encoding="utf-8")
            self.assertEqual(verify(text, config=path)["checks"]["clip_fit"]["status"], "FAIL")

    def test_clip_without_mesh_keeps_connector_evidence(self):
        with tempfile.TemporaryDirectory() as folder, patch("verifier.topology.data_dir", return_value=Path(folder)):
            seated = verify(CLIP)
            offset = verify(CLIP.replace("30 21", "32 21"))
        idx, = seated["checks"]["clip_fit"]["edges"]
        self.assertEqual(seated["connections"][idx]["clip_fit"]["pull"]["reason"], "MISSING_MESH")
        self.assertEqual(seated["status"], "UNKNOWN")
        self.assertEqual(offset["status"], "FAIL")
        self.assertEqual(offset["joints"][0]["axial"]["reason"], "CLIP_NOT_SEATED")

    def test_duplicate_and_disconnected_parts(self):
        r = verify(ROUND + "\n" + ROUND.splitlines()[0])
        self.assertEqual(r["checks"]["duplicates"]["pairs"], [[0, 6]])
        self.assertEqual(r["checks"]["static_collision"]["status"], "FAIL")
        self.assertTrue(any(hit["duplicate"] for hit in r["checks"]["static_collision"]["collisions"]))
        r = verify(ROUND + "\n1 4 500 0 0 1 0 0 0 1 0 0 0 1 3022.dat")
        self.assertEqual(r["checks"]["connectivity"]["status"], "FAIL")
        self.assertEqual(r["joints"][0]["status"], "PASS")

    def test_missing_meshes(self):
        with tempfile.TemporaryDirectory() as folder, patch("verifier.topology.data_dir", return_value=Path(folder)):
            r = verify(ROUND)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["checks"]["static_collision"]["missing_meshes"], list(range(6)))
        self.assertEqual(r["joints"][0]["rotation"]["reason"], "MISSING_MESH")

    def test_partial_mesh_loss_preserves_collision(self):
        text = (MODELS / "arm-blocked.ldr").read_text() + "\n1 4 0 -32 -10 1 0 0 0 1 0 0 0 1 3023.dat"
        original = Path.is_file
        with patch.object(Path, "is_file", lambda p: p.name != "3023b.cvx.obj" and original(p)):
            r = verify(text)
        self.assertEqual(r["status"], "FAIL")
        rotation = r["joints"][0]["rotation"]
        self.assertEqual(rotation["missing_meshes"], [6])
        self.assertEqual(rotation["parts"], [5, 0])
        self.assertEqual(rotation["first_blocked_deg"], 98)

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
