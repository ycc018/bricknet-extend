"""Re-run the unmodified verifier on every model, including modified versions."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy

from pipeline.controller import Engine, Limits
from pipeline.files import load
from pipeline.runtime import drive

MODELS = Path(__file__).parent / "models"


def engine_for(name, **limits):
    e = Engine("trial", "A small blue car", preferences={}, limits=Limits(external_first=True, **limits))
    e.add("input", (MODELS / name).read_text(encoding="utf-8"))
    return e


class VehicleEdits(unittest.TestCase):
    def test_refit_is_optional_and_requires_all_wheel_evidence(self):
        from pipeline.refit import build, _convert

        with TemporaryDirectory() as tmp:
            e = engine_for("pin-kart.ldr")
            result = drive(e, Path(tmp))
            self.assertEqual(result["status"], "STOPPED")
            self.assertEqual(result["candidates"][0]["pending"], ["retention"])
            self.assertFalse(result["accepted"])
            self.assertFalse(result["review_candidates"])
            proposed = build(e, "independent")
            self.assertFalse(proposed.result()["accepted"])
            self.assertIsNone(proposed.pool.current("C01")["report"])
            model = deepcopy(e.pool.current("C01"))
            rows = next(i["evidence"] for i in model["report"]["results"] if i["check"] == "retention")
            rows[1]["wheel_ids"] = rows[0]["wheel_ids"]
            with self.assertRaises(ValueError):
                _convert(model)

    def test_pin_and_integrated_base_get_real_13_check_reports(self):
        for path in ("pin-kart.ldr", "clip-2441.ldr"):
            with self.subTest(path=path), TemporaryDirectory() as tmp:
                engine = engine_for(path, mechanical=True, trials=1, checks=2)
                before = engine.pool.current("C01")
                result = drive(engine, Path(tmp))
                self.assertEqual(result["status"], "DELIVERED")
                self.assertEqual(result["used"]["checks"], 2)
                self.assertEqual(result["used"]["trials"], 1)
                self.assertEqual(result["accepted"][0]["version"], 2)
                self.assertEqual(result["edits"][0]["action"], "REFIT_AXLES")
                self.assertEqual(result["edits"][0]["source_sha256"], before["sha256"])
                self.assertEqual(len(result["reports"]), 2)
                final = load(Path(tmp)).pool.current("C01")
                self.assertEqual(len(final["report"]["results"]), 13)
                self.assertTrue(all(r["status"] == "PASS" for r in final["report"]["results"]))
                self.assertEqual(before["ldr"], (Path(tmp) / "C01/v1/model.ldr").read_text())
                self.assertIn("3829c01.dat", final["ldr"])
                self.assertIn("4079.dat", final["ldr"])
                self.assertEqual(final["ldr"].count("3483.dat"), 4)
                self.assertEqual(final["ldr"].count("32073.dat"), 2)

    def test_budget_and_part_protection(self):
        for flags in (
            dict(keep_tyres=True),
            dict(min_studs=True),
            dict(protected=(1,)),
            dict(trials=0),
            dict(checks=1),
        ):
            with self.subTest(flags=flags), TemporaryDirectory() as tmp:
                engine = engine_for("pin-kart.ldr", mechanical=True, **flags)
                result = drive(engine, Path(tmp))
                self.assertFalse(result["accepted"])
                self.assertEqual(result["used"]["trials"], 0)
                self.assertEqual(engine.pool.current("C01")["version"], 1)

    def test_repair_a_tilted_car_and_then_refit(self):
        with TemporaryDirectory() as tmp:
            e = engine_for("blue-tilted.ldr", mechanical=True, trials=2, checks=3)
            result = drive(e, Path(tmp))
            self.assertEqual([x["action"] for x in result["edits"]], ["RESEAT_PANELS", "REFIT_AXLES"])
            self.assertEqual(result["edits"][0]["moved"], [10, 23])
            self.assertEqual(result["status"], "DELIVERED")
            self.assertEqual(result["used"]["checks"], 3)
            self.assertEqual(result["accepted"][0]["version"], 3)


class MechanicalActions(unittest.TestCase):
    def test_color_can_include_dominant_kart_seats_unless_constraints_say_otherwise(self):
        from repair.mechanical import should_color_seats, match_paint

        text = (MODELS / "pin-kart.ldr").read_text()
        ids = [i for i, r in enumerate(text.splitlines()) if r.endswith("4079.dat")]
        self.assertEqual(len(ids), 2)
        evidence = dict(
            observed="black",
            observed_share=0.55,
            expected="blue",
            materials=[dict(color_code=0, part_ids=ids)],
        )
        model = {
            "ldr": text,
            "report": {
                "results": [
                    dict(check="body_color", status="FAIL", code="BODY_COLOR_MISMATCH", evidence=[evidence])
                ]
            },
        }
        for prompt in ("A blue go-kart", "一辆蓝色卡丁车"):
            self.assertTrue(should_color_seats(model, prompt, "blue"))
        for prompt in ("A blue go-kart with black seats", "一辆蓝色卡丁车，带黑色座椅", "A blue pickup"):
            self.assertFalse(should_color_seats(model, prompt, "blue"))
        self.assertFalse(should_color_seats(model, "Blue go-kart", "red"))
        tinted, changed = match_paint(text, "blue", include_seats=True)
        self.assertTrue(set(ids) <= set(changed))
        for i in ids:
            self.assertEqual(tinted.splitlines()[i].split()[1], "1")
        evidence["materials"] = []
        self.assertFalse(should_color_seats(model, "Blue go-kart", "blue"))

    def test_paint_timeout_delivers_original_instead_of_losing_the_verified_car(self):
        from test_display import report

        e = Engine(
            "timeout",
            "A blue car",
            preferences={"body_color": {"value": "blue"}},
            limits=Limits(paint=True, external_first=True, seconds=50),
        )
        e.add("car", (MODELS / "two-axles-tyres.ldr").read_text())
        q = e.run()["requests"][0]
        e.receive(report(q, body_color="FAIL"))
        paint = e.run()["requests"][0]
        e.used["seconds"] = 50
        result = e.run()
        self.assertEqual(result["status"], "DELIVERED")
        self.assertEqual(result["accepted"][0]["version"], 1)
        self.assertFalse(result["requests"])
        self.assertFalse(e.receive(report(paint)))

    def test_failed_edit_preserves_parent_and_does_not_repeat(self):
        from test_display import report
        from pipeline.runtime import _verify
        from unittest.mock import patch

        calls = []

        def break_child(folder, engine, q):
            calls.append(q["version"])
            return _verify(folder, engine, q) if q["version"] == 1 else report(q, stability="FAIL")

        with TemporaryDirectory() as tmp, patch("pipeline.runtime._verify", side_effect=break_child):
            e = engine_for("pin-kart.ldr", mechanical=True)
            result = drive(e, Path(tmp))
            self.assertEqual(result["status"], "STOPPED")
            self.assertEqual(calls, [1, 2])
            self.assertEqual(result["candidates"][0]["version"], 1)
            self.assertEqual(load(Path(tmp)).pool.current("C01")["classification"]["pending"], ["retention"])

    def test_recolor_body_keeps_tyres_and_hardware(self):
        from repair.mechanical import match_paint

        lines = (MODELS / "pin-kart.ldr").read_text()
        data, changed = match_paint(lines, "blue")
        self.assertEqual(match_paint(lines, "蓝色"), (data, changed))
        self.assertTrue(changed)
        for first, last in zip(lines.splitlines(), data.splitlines(), strict=True):
            self.assertEqual(first.split()[2:], last.split()[2:])
            if first.endswith(("51011.dat", "4079.dat", "47720.dat", "42610.dat")):
                self.assertEqual(first, last)
            elif first.endswith("3795.dat"):
                self.assertEqual(last.split()[1], "1")
        self.assertEqual(match_paint(lines, "unknown"), (lines, []))

    def test_paint_is_rechecked_before_acceptance_and_reversible(self):
        from test_display import report

        for conclusion in ("FAIL", "PASS"):
            with self.subTest(conclusion=conclusion):
                e = Engine(
                    "paint",
                    "A blue car",
                    preferences={"body_color": {"value": "blue"}},
                    limits=Limits(external_first=True, paint=True, checks=2),
                )
                e.add("source", (MODELS / "two-axles-tyres.ldr").read_text())
                q = e.run()["requests"][0]
                e.receive(report(q, body_color="FAIL"))
                child = e.run()
                self.assertFalse(child["accepted"])
                self.assertEqual(child["edits"][0]["action"], "PAINT_BODY")
                e.receive(report(child["requests"][0], body_color=conclusion))
                result = e.run()
                self.assertEqual(result["accepted"][0]["version"], 2 if conclusion == "PASS" else 1)
                self.assertEqual(result["used"]["trials"], 1)

    def test_repaint_of_front_runner_is_not_cancelled_by_a_spare_vehicle(self):
        from test_display import report

        for reply in ("PASS", "FAIL", "TIMEOUT"):
            with self.subTest(reply=reply):
                e = Engine(
                    "batch-paint", "A blue car", preferences={"body_color": {"value": "blue"}},
                    limits=Limits(external_first=True, paint=True, checks=3, seconds=50),
                )
                source = (MODELS / "two-axles-tyres.ldr").read_text()
                e.add("first", source)
                e.add("backup", source.replace("1 4 ", "1 14 "))
                batch = e.run()
                self.assertEqual(len(batch["requests"]), 2)
                for req in batch["requests"]:
                    self.assertTrue(e.receive(report(req, body_color="FAIL")))
                waiting = e.run()
                self.assertEqual(waiting["status"], "WAITING")
                self.assertEqual(len(waiting["requests"]), 1)
                changed = waiting["requests"][0]
                self.assertEqual((changed["candidate_id"], changed["version"]), ("C01", 2))
                self.assertEqual(waiting["accepted"], [])
                e = Engine.restore(e.snapshot())
                if reply == "TIMEOUT":
                    e.used["seconds"] = 50
                else:
                    self.assertTrue(e.receive(report(changed, body_color=reply)))
                final = e.run()
                self.assertEqual(final["status"], "DELIVERED")
                self.assertFalse(final["requests"])
                self.assertEqual(final["used"]["checks"], 3)
                self.assertEqual(final["used"]["trials"], 1)
                self.assertEqual(final["accepted"][0]["candidate_id"], "C01")
                self.assertEqual(final["accepted"][0]["version"], 2 if reply == "PASS" else 1)
                self.assertEqual(final["candidates"][1]["outcome"], "ELIGIBLE")
                if reply == "TIMEOUT":
                    self.assertFalse(e.receive(report(changed, body_color="PASS")))

    def test_two_failed_cars_share_the_trial_budget(self):
        from decision.repairability import RepairStudy

        e = Engine("share", "A car", limits=Limits(trials=6))
        for name in ("n10-12101-0.path", "t0.8_10.path"):
            study = RepairStudy((MODELS / name).read_text(encoding="utf8"))
            e.add(name, study.ldr, study.text)
        result = e.run()
        self.assertEqual([r["allocated"] for r in result["searches"]], [3, 3])
        self.assertLessEqual(result["used"]["trials"], 6)

    def test_four_fault_injections_reach_the_original_valid_geometry(self):
        text = (MODELS / "two-axles-tyres.ldr").read_text()
        lines = text.splitlines()
        for operation, erroneous in {
            "REPLACE_BEARING": text.replace("3700.dat", "32064b.dat", 1),
            "DEDUPLICATE": text + lines[1] + "\n",
            "ADD_WHEEL": "\n".join(p for i, p in enumerate(lines) if i not in (11, 15)) + "\n",
            "ADD_TYRE": "\n".join(lines[:-1]) + "\n",
        }.items():
            with self.subTest(operation=operation), TemporaryDirectory() as tmp:
                e = Engine(
                    "injected",
                    "A four-wheel chassis",
                    preferences={},
                    limits=Limits(external_first=True, mechanical=True, trials=1, checks=2),
                )
                e.add("mutation", erroneous)
                result = drive(e, Path(tmp))
                self.assertEqual(result["status"], "DELIVERED")
                self.assertEqual(result["edits"][0]["action"], operation)
                self.assertEqual(result["used"]["trials"], 1)
                self.assertEqual(result["used"]["checks"], 2)
                self.assertEqual(result["accepted"][0]["version"], 2)
                final = e.pool.current("C01")
                self.assertEqual(
                    sorted(q for q in lines if q.startswith("1 ")), sorted(final["ldr"].splitlines())
                )

    def test_ambiguous_duplicate_is_preserved(self):
        from repair.mechanical import propose

        line = "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3795.dat"
        model = {
            "ldr": line + "\n" + line.replace("1 4 ", "1 0 ") + "\n",
            "report": {
                "results": [
                    dict(check="parse", status="PASS"),
                    dict(check="duplicate", status="FAIL", evidence=[dict(part_ids=[0, 1])]),
                ]
            },
        }
        self.assertIsNone(propose(model))
