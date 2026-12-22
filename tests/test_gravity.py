import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pybullet as p

from verifier import verify
from verifier.contract import verify_request
from verifier.gravity import stability


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests/models"
SAMPLES = ROOT / "experiments/phase1/generated50"
TYRES = (MODELS / "two-axles-tyres.ldr").read_text()
RIMS = (MODELS / "two-axles.ldr").read_text()


class GravityTests(unittest.TestCase):
    def test_two_free_axles_support_the_chassis(self):
        report = verify_request(MODELS / "two-axles-tyres.request.json")
        self.assertFalse(report["unsupported"])
        self.assertEqual(len(report["results"]), 12)
        self.assertEqual({r["status"] for r in report["results"]}, {"PASS"})
        json.dumps(report, allow_nan=False)
        stable, ground = report["results"][-2:]
        state, = stable["evidence"]
        self.assertTrue(state["settled"])
        self.assertEqual(state["body_count"], 3)
        self.assertEqual(len(state["joint_angles_deg"]), 2)
        self.assertLess(state["tilt_deg"], 0.1)
        self.assertGreater(state["support_margin_ldu"], 39)
        self.assertEqual(state["part_ids"], [11, 12, 13, 14])
        self.assertLess(state["speed_ldu_s"], 1)
        self.assertLess(state["angular_speed_deg_s"], 2)
        surfaces = [e["surface_id"] for e in ground["evidence"] if "gap_ldu" in e]
        self.assertEqual(surfaces, [11, 12, 13, 14])
        plate, = [e for e in ground["evidence"] if "clearance_ldu" in e]
        self.assertEqual(plate["part_ids"], [0])
        self.assertAlmostEqual(plate["clearance_ldu"], 9, delta=0.02)

    def test_plate_at_rim_height_is_not_clear(self):
        self.assertNotIn("stability", verify(RIMS)["checks"])
        report = verify(RIMS, gravity=True)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["checks"]["stability"]["status"], "PASS")
        contact = report["checks"]["ground_contact"]
        self.assertEqual(contact["code"], "CHASSIS_GROUNDED")
        plate, = [e for e in contact["evidence"] if e.get("status") == "FAIL"]
        self.assertEqual(plate["part_ids"], [0])
        self.assertLess(plate["clearance_ldu"], 0.1)

    def test_missing_one_tyre_locates_lifted_rim(self):
        report = verify("\n".join(TYRES.splitlines()[:-1]), gravity=True)
        ground = report["checks"]["ground_contact"]
        self.assertEqual(ground["code"], "WHEEL_LIFTED")
        lifted, = [e for e in ground["evidence"] if e.get("code") == "WHEEL_LIFTED"]
        self.assertEqual(lifted["part_ids"], [10])
        self.assertAlmostEqual(lifted["gap_ldu"], 9, delta=0.02)

    def test_clip_simulation_is_conditional_and_preserves_both_failures(self):
        checks = verify((SAMPLES / "02.ldr").read_text(), gravity=True)["checks"]
        self.assertEqual(checks["mechanism"]["status"], "UNKNOWN")
        state, = checks["stability"]["evidence"]
        self.assertEqual(len(state["assumed_retained_axes"]), 4)
        self.assertGreater(max(abs(a) for a in state["joint_angles_deg"]), 1)
        ground = checks["ground_contact"]["evidence"]
        self.assertEqual([e["wheel_id"] for e in ground if e.get("code") == "WHEEL_LIFTED"], [4, 11])
        self.assertEqual([e["part_ids"] for e in ground if e.get("code") == "CHASSIS_GROUNDED"], [[0]])

    def test_integrated_wheels_need_distinguishable_surfaces(self):
        checks = verify((SAMPLES / "11.ldr").read_text(), gravity=True)["checks"]
        self.assertEqual(checks["stability"]["code"], "EXCESSIVE_TILT")
        self.assertGreater(checks["stability"]["evidence"][0]["tilt_deg"], 60)
        self.assertEqual(checks["ground_contact"]["status"], "FAIL")
        details = checks["ground_contact"]["evidence"]
        self.assertEqual([e["part_ids"] for e in details if e.get("status") == "UNKNOWN"], [[14]])

    def test_overturning_top_heavy_assembly(self):
        model = ["1 4 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat",
                 "1 2 50 -8 10 1 0 0 0 1 0 0 0 1 3795.dat"]
        model.extend(f"1 2 90 {-8 - 24 * i} 10 1 0 0 0 1 0 0 0 1 3003.dat" for i in range(1, 7))
        checks = verify("\n".join(model), gravity=True)["checks"]
        self.assertEqual(checks["stability"]["code"], "OVERTURNED")
        self.assertEqual(checks["ground_contact"]["code"], "NO_WHEEL_TARGET")

    def test_support_boundary_and_outside_projection(self):
        points = [np.array([[0., 0., 0.], [2., 0., 0.], [0., 0., 2.]])]
        cfg = dict(ground_tolerance_ldu=0.1, max_tilt_deg=5)
        for x, code in [(0.5, "OK"), (1.5, "MARGINAL_SUPPORT"), (2, "COM_OUTSIDE_SUPPORT")]:
            state = dict(tilt_deg=0, center_of_mass_ldu=[x, -1, 0.5])
            self.assertEqual(stability(points, state, cfg)["code"], code)
        self.assertEqual(stability([points[0][:2]], dict(tilt_deg=0), cfg)["status"], "UNKNOWN")

    def test_invalid_assembly_and_unknown_bodies_do_not_start_simulation(self):
        with patch("verifier.gravity.simulate") as simulate:
            for model, status, code in [
                (RIMS + "\n" + RIMS.splitlines()[1], "SKIPPED", "INVALID_ASSEMBLY"),
                ((SAMPLES / "35.ldr").read_text(), "UNKNOWN", "UNRESOLVED_BODIES"),
                ((SAMPLES / "03.ldr").read_text(), "SKIPPED", "INVALID_ASSEMBLY"),
                ("0 empty", "SKIPPED", "PARSE_REQUIRED"),
            ]:
                checks = verify(model, gravity=True)["checks"]
                for name in ("stability", "ground_contact"):
                    self.assertEqual((checks[name]["status"], checks[name]["code"]), (status, code))
            with tempfile.TemporaryDirectory() as folder, patch("verifier.topology.data_dir", return_value=Path(folder)):
                self.assertEqual(verify(RIMS, gravity=True)["checks"]["stability"]["code"], "MISSING_MESH")
            simulate.assert_not_called()

    def test_timeout_and_clearance_threshold(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "trial.yaml"
            config.write_text("settle_timeout_s: 0.01")
            checks = verify(TYRES, config=config, gravity=True)["checks"]
            self.assertEqual(checks["stability"]["code"], "SETTLE_TIMEOUT")
            self.assertEqual(checks["ground_contact"]["status"], "SKIPPED")
            config.write_text("min_clearance_ldu: 10")
            checks = verify(TYRES, config=config, gravity=True)["checks"]
            self.assertEqual(checks["ground_contact"]["code"], "LOW_CLEARANCE")
            config.write_text("settle_timeout_s: 0")
            with self.assertRaises(ValueError):
                verify(TYRES, config=config, gravity=True)

    def test_simulation_leaves_other_bullet_worlds_untouched(self):
        client = p.connect(p.DIRECT)
        self.addCleanup(p.disconnect, physicsClientId=client)
        first = verify(TYRES, gravity=True)
        second = verify(TYRES, gravity=True)
        self.assertEqual(first["checks"]["stability"], second["checks"]["stability"])
        self.assertEqual(first["checks"]["ground_contact"], second["checks"]["ground_contact"])
        self.assertEqual(p.getNumBodies(physicsClientId=client), 0)
