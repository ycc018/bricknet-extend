"""The presentation layer must be safe, offline, and independent of scoring."""

import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pipeline.controller import Engine, Limits
from pipeline.runtime import drive

MODELS = Path(__file__).parent / "models"


class Dashboard(unittest.TestCase):
    def test_highlight_actual_neural_parts_only_for_unedited_matching_generation(self):
        from pipeline.dashboard import _origin_groups
        from generators.builder import Vehicle

        v = Vehicle("kart", "red", 7201)
        v.deck()
        deck = len(v.parts)
        model = dict(cid="C01", version=1, parts=deck + 3 + 5)
        draw = dict(child_id="C01", version=1, seed=7201, action="GENERATE", format="ldr",
                    design=dict(color="red", kind="kart", fixed=3, attached=5, proposed=12),
                    body=dict(placed=[5, 6, 7, 11, 12]))
        assembly = "\n".join(v.parts + [v.parts[0]] * 8) + "\n"
        result = dict(generator=dict(name="guided"), generations=[draw])
        info = _origin_groups(result, model, assembly)
        self.assertEqual(info["base"], list(range(deck)))
        self.assertEqual(info["fixture"], list(range(deck, deck + 3)))
        self.assertEqual(info["neural"], list(range(deck + 3, deck + 8)))
        self.assertEqual(info["proposed"], 12)
        self.assertEqual(info["steps"], [5, 6, 7, 11, 12])
        self.assertIsNone(_origin_groups(result, model | dict(version=2), assembly))
        self.assertIsNone(_origin_groups(result, model | dict(cid="C02"), assembly))
        self.assertIsNone(_origin_groups(result, model, assembly.replace("3795.dat", "3001.dat", 1)))
        self.assertIsNone(_origin_groups({}, model, assembly))
        self.assertIsNone(_origin_groups(result | dict(generator=dict(name="bricknet")), model, assembly))
        for invalid in [dict(attached=0), dict(attached=99), dict(proposed=2), dict(fixed=-1)]:
            alt = dict(draw, design=draw["design"] | invalid)
            self.assertIsNone(_origin_groups(dict(result, generations=[alt]), model, assembly))
        for ids in [[5, 5, 6, 7, 8], [1, 6, 7, 8, 9], [5, 6, 7, 8, 100], [5, 6], None]:
            alt = dict(draw, body=dict(placed=ids))
            self.assertIsNone(_origin_groups(dict(result, generations=[alt]), model, assembly))
        bare = dict(draw, design=dict(color="red", kind="kart", proposed=8, attached=8),
                    body=dict(placed=list(range(1, 9))))
        hybrid = dict(generator=dict(name="hybrid"), generations=[bare])
        self.assertEqual(_origin_groups(hybrid, model, assembly)["fixture"], [])

    def test_next_step_distinguishes_failed_sampling_and_unfinished_reports(self):
        from pipeline.summary import next_step

        task = dict(status="STOPPED", reason="NO_VALID_CANDIDATE", candidates=[], accepted=[],
                    requests=[], generations=[{"error": "NO_EOS"}, {"error": "INSUFFICIENT_BODY"}])
        advice = next_step(task)
        self.assertIn("未生成完整序列 1 次", advice["summary"])
        self.assertIn("车身件不足 1 次", advice["summary"])
        self.assertIn("结构化生成", advice["action"])
        self.assertNotIn("13", advice["summary"])
        self.assertIsNone(next_step(task | {"status": "ACTIVE"}))
        self.assertIsNone(next_step(task | {"accepted": [{"candidate_id":"C01"}]}))
        self.assertIsNone(next_step(task | {"reason": "GENERATOR_UNAVAILABLE", "generator_error":"missing"}))
        self.assertNotIn("结构化生成", next_step(task | {"requests":[{}]})["action"])

    def test_next_step_uses_one_current_full_report_not_an_old_version_or_local_screen(self):
        from pipeline.summary import next_step

        cause = dict(scope="v0.1", failed=["static_collision"], pending=[], version=3, awaiting=False,
                     candidate_id="C02", request_id="R3", outcome="FAILED")
        local = dict(cause, scope="stage_one", candidate_id="C01", failed=[], outcome="INCOMPLETE")
        task = dict(status="STOPPED", reason="NO_FEASIBLE_ACTION", candidates=[local, cause],
                    accepted=[], requests=[], generations=[])
        hint = next_step(task)
        self.assertEqual(hint["candidate"], "C02")
        self.assertIn("静态碰撞", hint["summary"])
        self.assertIn("v3", hint["summary"])
        self.assertNotIn("13", hint["summary"])
        self.assertNotIn("改装已有任务", hint["action"])

    def test_token_estimate_is_taken_from_chosen_cut_only(self):
        from pipeline.summary import selected_cost

        plan = {"keep": 16, "estimates": [{"keep": 15, "cost": 301}, {"keep": 16, "cost": 243}]}
        self.assertEqual(selected_cost(plan), 243)
        self.assertIsNone(selected_cost(plan | {"keep": 12}))
        self.assertIsNone(selected_cost({}))

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "中文路径"
        self.folder.mkdir()

    def prepare(self, model="two-axles-tyres.ldr", **kwargs):
        e = Engine(
            "demo",
            '</script><b>mock</b> & "hello"',
            preferences={},
            limits=Limits(external_first=True, **kwargs),
        )
        e.add("input", (MODELS / model).read_text(encoding="utf-8"))
        return drive(e, self.folder)

    def test_round_trip_geometry_and_escaped_page(self):
        from pipeline.dashboard import publish

        self.prepare()
        before = (self.folder / "state.json").read_bytes()
        html = publish(self.folder)
        self.assertEqual(before, (self.folder / "state.json").read_bytes())
        text = html.read_text(encoding="utf8")
        self.assertNotIn("</script><b>", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("__RESULTS__", text)
        self.assertIn("accepted/C01-v1.glb", text)
        self.assertIn("accepted/C01-v1.ldr", text)
        raw = (self.folder / "accepted/C01-v1.glb").read_bytes()
        self.assertEqual(struct.unpack_from("<4sII", raw), (b"glTF", 2, len(raw)))
        doc = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
        self.assertEqual(len(doc["nodes"]), 15)
        self.assertEqual(doc["nodes"][11]["name"], "11 · 3483")
        self.assertEqual(len({n["name"] for n in doc["nodes"]}), 15)
        self.assertTrue(
            all("min" in a and "max" in a for a in doc["accessors"] if a.get("name") == "POSITION")
        )
        self.assertTrue(all("uri" not in b for b in doc["buffers"]))
        self.assertTrue(
            all(Path(self.folder / "accepted" / f"C01-v1.{ext}").is_file() for ext in ("ldr", "glb"))
        )
        import trimesh

        scene = trimesh.load_scene(self.folder / "accepted/C01-v1.glb", process=False)
        self.assertEqual(len(scene.graph.nodes_geometry), 15)
        self.assertAlmostEqual(scene.extents[0], 0.0568, delta=0.0003)
        # Both ends of the 99 LDU axle protrude past the rim faces.
        self.assertAlmostEqual(scene.extents[2], 99 * 0.0004, delta=0.0003)
        self.assertAlmostEqual(scene.bounds[0, 1], 0, delta=0.00001)

    def test_report_command_rebuilds_from_saved_task(self):
        from pipeline.cli import main

        self.prepare()
        self.assertEqual(main(["report", str(self.folder)]), 0)
        self.assertTrue((self.folder / "index.html").is_file())

    def test_highlights_follow_report_indices_not_part_names(self):
        from pipeline.dashboard import publish

        self.prepare("blue-tilted.ldr")
        page = publish(self.folder).read_text(encoding="utf8")
        data = json.loads(page.split('<script id="result" type="application/json">')[1].split("</script>")[0])
        model = data["models"][0]
        groups = model["groups"]
        axes = [g for g in groups if g["kind"] == "axis"]
        self.assertEqual(len(axes), 4)
        self.assertTrue(all(len(g["wheels"]) == 1 for g in axes))
        self.assertEqual(axes[0]["retention"], "UNKNOWN")
        clash = [g for g in groups if g["kind"] == "collision"]
        self.assertTrue(any(set(g["parts"]) == {3, 10} for g in clash))
        self.assertEqual(len(clash), 6)
        self.assertEqual(len({i for part in model["bill"] for i in part["ids"]}), model["parts"])

    def test_module_inspector_tracks_dual_axle_and_measured_clearance(self):
        from pipeline.dashboard import publish

        self.prepare()
        page = publish(self.folder).read_text(encoding="utf8")
        data = json.loads(page.split('<script id="result" type="application/json">')[1].split("</script>")[0])
        axes = data["models"][0]["groups"]
        self.assertEqual(len(axes), 2)
        for axle in axes:
            self.assertEqual(len(axle["wheels"]), 2)
            self.assertEqual(len(axle["tyres"]), 2)
            self.assertEqual(len(axle["shafts"]), 1)
            self.assertEqual(axle["retention"], "PASS")
            self.assertGreater(axle["samples"], 1)
            self.assertTrue(0 <= axle["play_ldu"] < 10)

    def test_per_view_metrics_do_not_guess_from_the_average(self):
        from pipeline.dashboard import _visual

        scores = [
            {"model": "siglip", "min_score": 0.5, "score": 0.62},
            {"view": "xm_zp", "score": 0.45},
            {"view": "xp_zp", "score": 0.79},
        ]
        pixels = [
            {"expected": "blue"},
            {"view": "xp_zp", "body_pixels": 20, "color_pixels": {"blue": 15}},
            {"view": "xm_zp", "body_pixels": 0, "color_pixels": {}},
        ]
        results = [dict(check="appearance", evidence=scores), dict(check="body_color", evidence=pixels)]
        views = _visual({"results": results})
        self.assertEqual(views["xp_zp"]["share"], 0.75)
        self.assertEqual(views["xp_zp"]["score"], 0.79)
        self.assertEqual(views["xm_zp"]["threshold"], 0.5)
        self.assertEqual(views["xm_zp"]["score"], 0.45)
        self.assertNotIn("share", views["xm_zp"])
        self.assertEqual(_visual({"results": []}), {})

    def test_export_parts_table_for_each_delivered_version(self):
        from pipeline.dashboard import publish
        import csv

        self.prepare()
        file = publish(self.folder)
        self.assertIn("accepted/C01-v1-parts.csv", file.read_text("utf8"))
        with (self.folder / "accepted/C01-v1-parts.csv").open(encoding="utf-8-sig") as src:
            rows = list(csv.DictReader(src))
        self.assertEqual(sum(int(r["数量"]) for r in rows), 15)
        self.assertEqual(sum(int(r["数量"]) for r in rows if r["零件型号"] == "3483"), 4)
        self.assertEqual(sorted(int(i) for r in rows for i in r["实例编号"].split(" ")), list(range(15)))

    def test_untrusted_annotations_never_select_out_of_bounds_parts(self):
        from pipeline.dashboard import _groups

        report = {
            "results": [
                {
                    "check": "rotation",
                    "evidence": [{"target_id": "bad", "part_ids": [-1], "wheel_ids": [99]}],
                },
                {"check": "static_collision", "evidence": [{"part_ids": [0, 3]}, {"part_ids": [0, True]}]},
            ]
        }
        self.assertEqual(_groups(report, 3), [])

    def test_integrated_run_creates_an_offline_page(self):
        from pipeline.cli import main

        target = self.folder / "生成"
        self.assertEqual(
            main(["run", str(MODELS / "two-axles-tyres.ldr"), "--out", str(target), "--no-visual"]), 0
        )
        self.assertTrue((target / "index.html").is_file())
        self.assertTrue((target / "accepted/C01-v1.glb").is_file())

    def test_no_glb_when_incomplete_or_missing_meshes(self):
        from pipeline.dashboard import publish

        result = self.prepare("pin-kart.ldr")
        self.assertFalse(result["accepted"])
        with patch("pipeline.dashboard.vehicle_geometry", side_effect=FileNotFoundError("mesh")):
            data = publish(self.folder).read_text(encoding="utf-8")
        self.assertIn("PIN_RETENTION_UNVERIFIED", data)
        self.assertIn("改装已有任务", data)
        self.assertIn("防脱", data)
        self.assertNotIn("accepted/C01", data)
        self.assertFalse((self.folder / "accepted").exists())

    def test_no_export_of_modified_source(self):
        from pipeline.dashboard import publish

        self.prepare()
        (self.folder / "C01/v1/model.ldr").write_text("0 altered\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            publish(self.folder)
        self.assertFalse((self.folder / "accepted/C01-v1.glb").exists())
