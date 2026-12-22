import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bricknet as bn
from scipy.spatial.transform import Rotation

from verifier.contract import read_request, verify_request


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests" / "models"
GENERATED = ROOT / "experiments" / "phase1" / "generated50"
ROUND = (ROOT / "axis-review/round-round.ldr").read_text()
WHEELS = (MODELS / "two-axles.ldr").read_text()
SWEEP = {"target": "independent_axes", "range_deg": 360}


class ContractTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "请求.json"
        self.request = dict(schema_version="0.1", request_id="请求-8", candidate_id="arm",
                            version=3, model_path="模型.ldr", required={"sweep": SWEEP})

    def report(self, text, required, preferred=None):
        request = dict(self.request, required=required)
        if preferred is not None:
            request["preferred"] = preferred
        (self.path.parent / "模型.ldr").write_text(text, encoding="utf-8-sig")
        self.path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8-sig")
        r = verify_request(self.path)
        identity = ("schema_version", "request_id", "candidate_id", "version")
        self.assertEqual(set(r), {*identity, "results", "unsupported"})
        for key in identity:
            self.assertEqual(r[key], self.request[key])
        names = [x["check"] for x in r["results"]] + r["unsupported"]
        self.assertCountEqual(names, list(required) + list(preferred or {}))
        for row in r["results"]:
            self.assertEqual(set(row), {"check", "status", "code", "reason", "evidence"})
            self.assertTrue(row["reason"] and row["code"])
            self.assertIsInstance(row["evidence"], list)
        self.assertNotIn("null", json.dumps(r, allow_nan=False))
        return {x["check"]: x for x in r["results"]}, r["unsupported"]

    def test_collision_preserves_zero_and_sample_interval(self):
        rows, unsupported = self.report((MODELS / "arm-blocked.ldr").read_text(),
                                        {"sweep": SWEEP, "stability": {}}, {"body_color": {"value": "red"}})
        self.assertEqual(unsupported, [])
        self.assertEqual(list(rows), ["sweep", "stability", "body_color"])
        self.assertEqual(rows["body_color"]["status"], "UNKNOWN")
        self.assertEqual(rows["stability"]["status"], "SKIPPED")
        self.assertEqual(rows["stability"]["evidence"][0]["depends_on"], "sweep")
        self.assertEqual((rows["sweep"]["status"], rows["sweep"]["code"]), ("FAIL", "ROTATION_COLLISION"))
        hit, = rows["sweep"]["evidence"]
        self.assertEqual(hit["part_ids"], [5, 0])
        self.assertEqual((hit["last_clear_deg"], hit["first_blocked_deg"]), (96, 98))
        self.assertAlmostEqual(hit["penetration_ldu"], 1.324, places=3)

    def test_partial_coverage_keeps_both_axles(self):
        rows, _ = self.report(WHEELS.replace("-40 -14 31 ", "-40 -14 58.5 "), {"mount": {}, "sweep": SWEEP})
        self.assertEqual(rows["mount"]["code"], "SHALLOW_INSERTION")
        loose, = [e for e in rows["mount"]["evidence"] if e["status"] == "UNKNOWN"]
        self.assertEqual((loose["target_id"], loose["part_ids"]), ("axis_0", [5, 3]))
        self.assertEqual((loose["insertion_ldu"], loose["insertion_ratio"]), (1, 0.05))
        self.assertEqual((rows["sweep"]["status"], rows["sweep"]["code"]), ("UNKNOWN", "PARTIAL_COVERAGE"))
        skipped, passed = rows["sweep"]["evidence"]
        self.assertEqual((skipped["status"], skipped["code"], skipped["depends_on"]),
                         ("SKIPPED", "MOUNT_UNCERTAIN", "mount"))
        self.assertEqual((passed["target_id"], passed["status"]), ("axis_1", "PASS"))

    def test_initial_collision_keeps_zero_but_omits_unknown_angle(self):
        g = bn.parse_ldr((MODELS / "arm-blocked.ldr").read_text())
        g.transforms[3:, :3, :3] = Rotation.from_euler("z", 180, degrees=True).as_matrix() @ g.transforms[3:, :3, :3]
        rows, _ = self.report(bn.graph_to_ldr(g), {"sweep": SWEEP, "retention": {}})
        hit, = rows["sweep"]["evidence"]
        self.assertEqual(hit["first_blocked_deg"], 0)
        self.assertNotIn("last_clear_deg", hit)
        self.assertEqual(rows["retention"]["status"], "SKIPPED")

    def test_wheel_scope_excludes_auxiliary_hinges(self):
        text = WHEELS + """
1 7 0 -24 -10 1 0 0 0 1 0 0 0 1 3937.dat
1 7 0 -24 -10 1 0 0 0 1 0 0 0 1 3938.dat"""
        wheels, _ = self.report(text, {"sweep": dict(SWEEP, target="wheel_groups")})
        axes, _ = self.report(text, {"sweep": SWEEP})
        self.assertEqual(wheels["sweep"]["status"], "PASS")
        self.assertEqual(len(wheels["sweep"]["evidence"]), 2)
        self.assertEqual(axes["sweep"]["status"], "FAIL")
        self.assertCountEqual([e["status"] for e in axes["sweep"]["evidence"]], ["PASS", "PASS", "FAIL"])

    def test_lock_and_sweep_have_different_meanings(self):
        locked = (ROOT / "axis-review/round-cross.ldr").read_text()
        rows, _ = self.report(locked, {"rotation": {}, "sweep": SWEEP})
        self.assertEqual(rows["rotation"]["code"], "FIXED_PATH_LOCK")
        self.assertEqual(rows["rotation"]["evidence"][0]["locked_path"], [1, 0, 2, 3])
        self.assertEqual(rows["sweep"]["status"], "SKIPPED")
        self.assertEqual(rows["sweep"]["evidence"][0]["depends_on"], "rotation")

    def test_clip_clearance_does_not_prove_retention(self):
        model = (MODELS / "wheel-clip.ldr").read_text()
        rows, _ = self.report(model, {"wheel_count": {"expected": 1}, "alignment": {}, "mount": {},
                                      "rotation": {}, "sweep": dict(SWEEP, target="wheel_groups"), "retention": {}})
        self.assertEqual(rows["wheel_count"]["evidence"][0]["observed"], 1)
        for key in ("alignment", "mount", "rotation", "sweep"):
            self.assertEqual(rows[key]["status"], "PASS")
        self.assertEqual(rows["mount"]["evidence"][0]["target_id"], "axis_0")
        self.assertEqual(rows["retention"]["status"], "UNKNOWN")
        self.assertEqual(rows["retention"]["code"], "CLIP_RETENTION_UNVERIFIED")
        detail, = rows["retention"]["evidence"]
        self.assertEqual((detail["module"], detail["tyre_ids"]), ("wheel_clip", [2]))
        self.assertEqual(detail["pull"][0]["observation"], "DEPTH_RISE")
        rows, _ = self.report(model.replace("30 21", "34 21"), {"mount": {}, "retention": {}})
        self.assertEqual(rows["retention"]["code"], "CLIP_NOT_SEATED")
        self.assertEqual(rows["retention"]["status"], "FAIL")

    def test_pin_geometry_does_not_claim_physical_retention(self):
        model = """1 0 -110 10 6 0 0 -1 -1 0 0 0 1 0 11458.dat
1 19 -120 0 0 -1 0 0 0 -1 0 0 0 1 3749.dat
1 0 -129.75 0 0 0 0 1 0 1 0 -1 0 0 18976.dat
1 0 -135.75 0 0 0 0 -1 0 1 0 1 0 0 18977.dat"""
        rows, _ = self.report(model, {"retention": {}, "sweep": SWEEP})
        self.assertEqual(rows["sweep"]["status"], "PASS")
        self.assertEqual(rows["retention"]["code"], "PIN_RETENTION_UNVERIFIED")
        detail, = rows["retention"]["evidence"]
        self.assertEqual(detail["positive"]["code"], "PIN_OPEN_PATH")
        self.assertLess(detail["negative"]["stop_at_ldu"], detail["negative"]["loss_at_ldu"])
        self.assertEqual(detail["tyre_ids"], [3])

    def test_cylindrical_wheel_axle_in_bush(self):
        rows, _ = self.report((GENERATED / "18.ldr").read_text(),
                              {"mount": {}, "retention": {}, "sweep": dict(SWEEP, target="wheel_groups")})
        self.assertEqual(rows["mount"]["status"], "PASS")
        self.assertEqual([e["insertion_ldu"] for e in rows["mount"]["evidence"]], [20, 20])
        self.assertEqual(rows["sweep"]["status"], "PASS")
        self.assertEqual(rows["retention"]["status"], "UNKNOWN")
        for e in rows["retention"]["evidence"]:
            self.assertEqual((e["module"], e["support_ids"]), ("wheel_journal", [1]))
            self.assertEqual(e["code"], "JOURNAL_RETENTION_UNVERIFIED")
            self.assertEqual({e[k]["status"] for k in ("positive", "negative")}, {"PASS", "UNKNOWN"})

    def test_pulleys_require_tyres_and_bearings_require_full_engagement(self):
        scope = {"wheel_count": {"expected": 4}, "mount": {}, "sweep": dict(SWEEP, target="wheel_groups")}
        rows, _ = self.report((GENERATED / "35.ldr").read_text(), scope)
        self.assertEqual(rows["wheel_count"]["evidence"][0]["part_ids"], [5, 7, 11, 13])
        self.assertEqual(rows["sweep"]["status"], "UNKNOWN")
        rows, _ = self.report((GENERATED / "40.ldr").read_text(), scope)
        self.assertEqual(rows["wheel_count"]["evidence"][0]["observed"], 3)
        self.assertEqual(rows["mount"]["code"], "PARTIAL_BEARING_FIT")
        partial, = [e for e in rows["mount"]["evidence"] if e["status"] == "UNKNOWN"]
        self.assertEqual(partial["part_ids"], [0, 1])
        self.assertAlmostEqual(partial["insertion_ratio"], 17.75 / 20)
        rows, _ = self.report((GENERATED / "50.ldr").read_text(), scope)
        self.assertEqual(rows["wheel_count"]["evidence"][0]["observed"], 3)
        self.assertEqual(rows["sweep"]["evidence"][0]["tyre_ids"], [7])

    def test_missing_required_wheels_cannot_be_replaced_by_another_axis(self):
        rows, _ = self.report((GENERATED / "25.ldr").read_text(),
                              {"wheel_count": {"expected": 4}, "rotation": {}, "alignment": {},
                               "mount": {}, "retention": {}, "sweep": dict(SWEEP, target="wheel_groups")})
        self.assertEqual(rows["wheel_count"]["status"], "FAIL")
        for key in ("rotation", "alignment", "mount", "retention", "sweep"):
            self.assertEqual(rows[key]["status"], "UNKNOWN")
            self.assertIn("NO_WHEEL_TARGET", [e.get("cause") for e in rows[key]["evidence"]])

    def test_unresolved_wheel_evidence_identifies_the_cause(self):
        for model, cause, ids, stem in [
            ("01", "INTEGRATED_WHEELS", [1, 6], "122c01"),
            ("35", "UNASSIGNED_WHEELS", [5, 7, 11, 13], "4185a"),
        ]:
            with self.subTest(model=model):
                rows, _ = self.report((GENERATED / f"{model}.ldr").read_text(), {"retention": {}})
                self.assertEqual(rows["retention"]["code"], "JOINT_UNRESOLVED")
                detail, = rows["retention"]["evidence"]
                self.assertEqual((detail["cause"], detail["part_ids"]), (cause, ids))
                self.assertEqual(detail["models"], [stem] * len(ids))

    def test_partial_coverage_keeps_the_unassigned_wheel(self):
        rows, _ = self.report((GENERATED / "37.ldr").read_text(), {"retention": {}})
        self.assertEqual(rows["retention"]["code"], "PARTIAL_COVERAGE")
        details = rows["retention"]["evidence"]
        self.assertEqual([e["part_ids"] for e in details if e.get("cause") == "UNASSIGNED_WHEELS"], [[1]])
        self.assertEqual(sum(e["status"] == "SKIPPED" for e in details), 4)

    def test_gravity_checks_keep_the_requested_scope(self):
        rows, unsupported = self.report(WHEELS, {"ground_contact": {}}, {"straight_roll": {}})
        self.assertEqual(unsupported, [])
        self.assertEqual(list(rows), ["ground_contact", "straight_roll"])
        self.assertEqual(rows["straight_roll"]["status"], "SKIPPED")
        self.assertEqual(rows["ground_contact"]["code"], "CHASSIS_GROUNDED")
        rows, _ = self.report(WHEELS, {"stability": {}})
        self.assertEqual(list(rows), ["stability"])
        self.assertEqual(rows["stability"]["status"], "PASS")
        rows, _ = self.report("0 no parts", {"stability": {}, "ground_contact": {}})
        self.assertTrue(all(row["code"] == "PARSE_REQUIRED" for row in rows.values()))

    def test_extra_wheel_on_a_handle_is_not_a_proven_pivot(self):
        rows, _ = self.report((GENERATED / "37.ldr").read_text(),
                              {"wheel_count": {"expected": 4}, "rotation": {}})
        self.assertEqual(rows["wheel_count"]["evidence"][0]["observed"], 5)
        self.assertEqual(rows["rotation"]["status"], "UNKNOWN")
        missing, = [e for e in rows["rotation"]["evidence"] if e["status"] == "UNKNOWN"]
        self.assertEqual(missing["part_ids"], [1])

    def test_lost_support_takes_priority_over_pass(self):
        rows, _ = self.report("\n".join(WHEELS.splitlines()[:-1]), {"retention": {}})
        self.assertEqual(rows["retention"]["code"], "SUPPORT_LOST")
        passed, failed = rows["retention"]["evidence"]
        self.assertEqual((passed["status"], failed["status"]), ("PASS", "FAIL"))
        self.assertAlmostEqual(passed["axial_play_ldu"], 2, delta=0.02)
        self.assertIn("loss_at_ldu", failed["positive"])

    def test_requested_scope_and_empty_targets(self):
        rows, unsupported = self.report(ROUND, {"rotation": {}, "sweep": SWEEP},
                                        {"wheel_count": {"expected": 4}, "appearance": {}, "steering": {}})
        self.assertEqual(unsupported, ["steering"])
        self.assertEqual(rows["appearance"]["status"], "UNKNOWN")
        self.assertEqual(rows["rotation"]["status"], "PASS")
        self.assertEqual(rows["sweep"]["evidence"][0]["sampled_range_deg"], 360)
        self.assertEqual(rows["wheel_count"]["status"], "FAIL")
        rows, _ = self.report(ROUND, {"sweep": dict(SWEEP, target="wheel_groups")})
        self.assertEqual(rows["sweep"]["status"], "UNKNOWN")
        rows, unsupported = self.report(ROUND, {"sweep": dict(SWEEP, range_deg=90)})
        self.assertEqual((rows, unsupported), ({}, ["sweep"]))

    def test_parse_error_skips_dependencies_only(self):
        rows, unsupported = self.report("0 empty\n1 0", {"parse": {}, "connectivity": {}, "straight_roll": {}})
        self.assertEqual(rows["parse"]["status"], "FAIL")
        self.assertEqual(rows["parse"]["evidence"], [{"line": 2}])
        self.assertEqual(rows["connectivity"]["status"], "SKIPPED")
        self.assertEqual(rows["connectivity"]["evidence"][0]["depends_on"], "parse")
        self.assertEqual(unsupported, [])
        self.assertEqual(rows["straight_roll"]["code"], "PARSE_REQUIRED")

    def test_duplicate_and_static_collision(self):
        text = ROUND + "\n" + ROUND.splitlines()[0]
        rows, _ = self.report(text, {"duplicate": {}, "static_collision": {}})
        self.assertEqual(rows["duplicate"]["code"], "DUPLICATE_PLACEMENT")
        self.assertEqual(rows["duplicate"]["evidence"][0]["part_ids"], [0, 6])
        self.assertEqual(rows["static_collision"]["code"], "STATIC_COLLISION")
        pair = next(e for e in rows["static_collision"]["evidence"] if e["part_ids"] == [0, 6])
        self.assertGreater(pair["penetration_ldu"], 0)

    def test_missing_mesh_and_unresolved_wheel_count(self):
        with patch("verifier.topology.data_dir", return_value=self.path.parent):
            rows, _ = self.report(ROUND, {"static_collision": {}, "sweep": SWEEP})
        self.assertEqual(rows["static_collision"]["code"], "MISSING_MESH")
        self.assertEqual(rows["sweep"]["status"], "UNKNOWN")
        model = "1 0 0 0 0 1 0 0 0 1 0 0 0 1 122c02.dat"
        rows, _ = self.report(model, {"wheel_count": {"expected": 2}, "sweep": SWEEP})
        self.assertEqual(rows["wheel_count"]["evidence"][0]["observed"], 2)
        self.assertEqual(rows["sweep"]["status"], "UNKNOWN")
        rows, _ = self.report(model.replace("122c02", "3137c02"), {"wheel_count": {"expected": 2}})
        self.assertEqual(rows["wheel_count"]["status"], "UNKNOWN")
        self.assertNotIn("observed", rows["wheel_count"]["evidence"][0])

    def test_invalid_request_is_an_interface_error(self):
        for change in [dict(version=True), dict(version=0), dict(schema_version="0.2"), dict(request_id=""),
                       dict(required={}), dict(preferred={"sweep": SWEEP}), dict(model_path="test.txt"),
                       dict(required={"wheel_count": {"expected": True}}), dict(required={"sweep": {}})]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.path.write_text(json.dumps(self.request | change), encoding="utf-8")
                read_request(self.path)
        self.path.write_text('{"version":1,"version":2}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            read_request(self.path)
