import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pybullet as p

from verifier import verify
from verifier.contract import verify_request

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests/models"
TYRES = (MODELS / "two-axles-tyres.ldr").read_text()
SAMPLES = ROOT / "experiments/phase1/generated50"


class RollTests(unittest.TestCase):
    def test_free_roll_preserves_settled_evidence(self):
        checks = verify(TYRES, roll=True)["checks"]
        prior = verify(TYRES, gravity=True)["checks"]
        self.assertNotIn("straight_roll", prior)
        self.assertEqual(checks["stability"], prior["stability"])
        roll = checks["straight_roll"]
        self.assertEqual(roll["status"], "PASS")
        state, *wheels = roll["evidence"]
        self.assertGreater(state["distance_ldu"], 100)
        self.assertLess(state["max_lateral_ldu"], 1)
        self.assertEqual(len(wheels), 4)
        for w in wheels:
            self.assertAlmostEqual(w["radius_ldu"], 31, delta=0.02)
            self.assertGreater(w["rotation_deg"], 200)
            self.assertLess(w["slip_ratio"], 0.1)

    def test_sliding_does_not_pass_as_rolling(self):
        push = p.resetBaseVelocity

        def slide(robot, linearVelocity, physicsClientId):
            for i in (0, 1):
                p.changeDynamics(robot, i, lateralFriction=0, physicsClientId=physicsClientId)
            push(robot, linearVelocity=linearVelocity, physicsClientId=physicsClientId)

        with patch("verifier.gravity.p.resetBaseVelocity", side_effect=slide):
            roll = verify(TYRES, roll=True)["checks"]["straight_roll"]
        self.assertEqual(roll["status"], "FAIL")
        self.assertGreater(roll["evidence"][0]["distance_ldu"], 100)
        self.assertGreater(roll["evidence"][1]["slip_ratio"], 0.8)

    def test_ground_failure_and_hidden_axles(self):
        with patch("verifier.gravity.p.resetBaseVelocity") as launch:
            for text, status in [((SAMPLES / "01.ldr").read_text(), "UNKNOWN"),
                                 ((SAMPLES / "02.ldr").read_text(), "SKIPPED"),
                                 ("0 empty", "SKIPPED")]:
                self.assertEqual(verify(text, roll=True)["checks"]["straight_roll"]["status"], status)
            launch.assert_not_called()

    def test_opposite_axes_and_limits(self):
        text = (SAMPLES / "18.ldr").read_text()
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "trial.yaml"
            for param, code in [("min_roll_distance_ldu: 500", "ROLL_TOO_SHORT"),
                                ("max_yaw_deg: 0.01", "YAW_EXCEEDED"),
                                ("max_lateral_ldu: 0.01", "LATERAL_DRIFT"),
                                ("max_tilt_deg: 0.1", "ROLL_UNSTABLE")]:
                config.write_text(param)
                roll = verify(text, roll=True, config=config)["checks"]["straight_roll"]
                self.assertEqual(roll["code"], code)
            config.write_text("roll_duration_s: 0")
            with self.assertRaises(ValueError):
                verify(text, roll=True, config=config)

    def test_request_only_reports_requested_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "request.json"
            (path.parent / "model.ldr").write_text((SAMPLES / "18.ldr").read_text())
            path.write_text(json.dumps(dict(schema_version="0.1", request_id="r", candidate_id="c", version=1,
                                            model_path="model.ldr", required={"straight_roll": {}})))
            report = verify_request(path)
        self.assertEqual(report["unsupported"], [])
        result, = report["results"]
        self.assertEqual(result["check"], "straight_roll")
        self.assertEqual(result["status"], "PASS")
        state, left, right = result["evidence"]
        self.assertEqual(len(state["assumed_retained_axes"]), 2)
        self.assertGreater(min(left["rotation_deg"], right["rotation_deg"]), 0)
        json.dumps(report, allow_nan=False)
