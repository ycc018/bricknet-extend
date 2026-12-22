import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bricknet.collision import data_dir

from verifier import verify
from verifier.contract import read_request, verify_request
from verifier.topology import parse_model
from verifier.views import VIEWS, render
from verifier.visual import MODEL, appearance, body_color


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "tests/models"
SAMPLES = ROOT / "experiments/phase1/generated50"
RED = {"body_color": {"value": "red"}}
CFG = {"min_body_visibility": 0.1, "min_body_color_share": 0.5}


class VisualTests(unittest.TestCase):
    def test_thresholds_and_descriptions_are_checked_at_request_boundary(self):
        base = json.loads((MODELS / "visual.request.json").read_text())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "request.json")
            for params in [{"body_color": {}}, {"body_color": {"value": " "}},
                           {"appearance": {"description": 12}}, {"appearance": {"min_score": True}},
                           {"appearance": {"min_score": 1.1}}, {"appearance": {"threshold": 0.9}}]:
                with self.subTest(params=params), self.assertRaises(ValueError):
                    path.write_text(json.dumps(dict(base, required=params, preferred={})))
                    read_request(path)

    def test_parse_failure_and_missing_mesh_do_not_become_mismatches(self):
        with patch("verifier.visual.render") as renderer:
            report = verify("", visual=RED)
            self.assertEqual(report["checks"]["body_color"]["status"], "SKIPPED")
            with tempfile.TemporaryDirectory() as folder, patch("verifier.visual.data_dir", return_value=Path(folder)):
                report = verify((MODELS / "two-axles-tyres.ldr").read_text(), visual=RED | {"appearance": {}})
            renderer.assert_not_called()
        self.assertEqual(report["checks"]["parse"]["status"], "PASS")
        for name in ("body_color", "appearance"):
            r = report["checks"][name]
            self.assertEqual((r["status"], r["code"]), ("UNKNOWN", "MISSING_VISUAL_MESH"))
            self.assertEqual(r["evidence"][0]["part_ids"], list(range(15)))

    def test_unrequested_visual_checks_do_not_render(self):
        with patch("verifier.visual.render") as renderer:
            r = verify_request(MODELS / "straight-roll.request.json")
            renderer.assert_not_called()
        self.assertEqual(len(r["results"]), 13)

    def test_insufficient_or_mixed_evidence(self):
        for surfaces, code in [
            ([(0, 0, 95), (1, 4, 5)], "BODY_NOT_VISIBLE"),
            ([(1, 16, 100)], "COLOR_UNCERTAIN"),
            ([(1, 47, 100)], "COLOR_UNCERTAIN"),
            ([(1, 4, 50), (2, 1, 50)], "COLOR_UNCERTAIN"),
        ]:
            with self.subTest(surfaces=surfaces):
                views = [(dict(visible_pixels=100), surfaces)] * 4
                row = body_color("red", views, {0}, True, CFG)
                self.assertEqual((row["status"], row["code"]), ("UNKNOWN", code))

    def test_one_strong_view_cannot_decide_the_color(self):
        views = [(dict(visible_pixels=100), [(0, 4, 100)])]
        views.extend([(dict(visible_pixels=100), [(0, 4, 50), (1, 1, 50)])] * 3)
        self.assertEqual(body_color("red", views, set(), True, CFG)["code"], "COLOR_UNCERTAIN")

    def test_semantics_preserves_each_view_and_compares_only_when_requested(self):
        views = [(dict(view=name, visible_pixels=100), [(0, 4, 100)]) for name in VIEWS]
        with tempfile.TemporaryDirectory() as folder, patch("verifier.visual.data_dir", return_value=Path(folder)):
            params = {"description": "A red car."}
            self.assertEqual(appearance(params, [], views)["code"], "MISSING_VISUAL_MODEL")
            weights = Path(folder, "models", MODEL, "model.safetensors")
            weights.parent.mkdir(parents=True)
            weights.touch()
            with patch("verifier.visual.siglip_scores", return_value=[0.5, 0.6, 0.7, 0.8]):
                for limit, status, code in [
                    ({}, "UNKNOWN", "SCORE_ONLY"),
                    ({"min_score": 0.5}, "PASS", "OK"),
                    ({"min_score": 0.7}, "UNKNOWN", "APPEARANCE_VIEW_CONFLICT"),
                    ({"min_score": 0.9}, "FAIL", "APPEARANCE_MISMATCH"),
                ]:
                    row = appearance(params | limit, [], views)
                    self.assertEqual((row["status"], row["code"]), (status, code))
                    self.assertAlmostEqual(row["evidence"][0]["score"], 0.65)
                    self.assertEqual([e["score"] for e in row["evidence"][1:]], [0.5, 0.6, 0.7, 0.8])


@unittest.skipUnless((data_dir() / "glb/3001.glb").is_file(), "需要 BrickNet 的 GLB 外观资源")
class RenderTests(unittest.TestCase):
    def test_hidden_insert_has_no_visible_pixels(self):
        g, _ = parse_model("1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n"
                           "1 1 0 8 0 1 0 0 0 1 0 0 0 1 3024.dat")
        _, views = render(g, ["3001", "3024"], None)
        for detail, surfaces in views:
            self.assertEqual(detail["part_ids"], [0])
            self.assertEqual(surfaces, [(0, 4, detail["visible_pixels"])])

    def test_one_render_for_both_checks_and_no_wheel_color_vote(self):
        with tempfile.TemporaryDirectory() as folder, patch("verifier.visual.render", wraps=render) as renderer:
            with patch("verifier.visual.MODEL", "absent-model"):
                report = verify_request(MODELS / "visual.request.json", views_dir=Path(folder, "views"))
            renderer.assert_called_once()
            self.assertFalse(report["unsupported"])
            body, match = report["results"][-2:]
            self.assertEqual(match["code"], "MISSING_VISUAL_MODEL")
            self.assertEqual((body["check"], body["status"]), ("body_color", "PASS"))
            summary, *views = body["evidence"]
            self.assertEqual(summary["observed_share"], 1)
            self.assertEqual(summary["excluded_part_ids"], [3, 4, 5, 8, 9, 10, 11, 12, 13, 14])
            self.assertEqual(summary["materials"], [dict(color_code=4, part_ids=[0, 1, 2, 6, 7])])
            self.assertEqual(len(views), 4)
            for view in views:
                self.assertTrue(Path(folder, view["image"]).is_file())
                self.assertLess(view["body_pixels"], view["visible_pixels"])
                self.assertEqual(view["color_pixels"], {"red": view["body_pixels"]})
            self.assertNotIn("null", json.dumps(report, allow_nan=False))

    def test_integrated_red_wheels_do_not_make_grey_car_red(self):
        row = verify((SAMPLES / "01.ldr").read_text(), visual=RED)["checks"]["body_color"]
        self.assertEqual((row["status"], row["code"]), ("FAIL", "BODY_COLOR_MISMATCH"))
        self.assertEqual(row["evidence"][0]["expected_share"], 0)
        self.assertEqual(row["evidence"][0]["observed"], "grey")

    def test_mechanical_failure_does_not_skip_color(self):
        checks = verify((SAMPLES / "04.ldr").read_text(), required_wheels=4,
                        visual={"body_color": {"value": "绿色"}})["checks"]
        self.assertEqual(checks["static_collision"]["status"], "FAIL")
        self.assertEqual(checks["wheel_count"]["status"], "FAIL")
        self.assertEqual(checks["body_color"]["status"], "PASS")

    def test_competing_sides_are_not_a_mismatch(self):
        for model, color in [("27.ldr", "blue"), ("36.ldr", "red")]:
            with self.subTest(model=model):
                row = verify((SAMPLES / model).read_text(), visual={"body_color": {"value": color}})
                result = row["checks"]["body_color"]
                self.assertEqual((result["status"], result["code"]), ("UNKNOWN", "COLOR_VIEW_CONFLICT"))
                self.assertEqual({v["dominant_color"] for v in result["evidence"][1:]}, {"black", color})
