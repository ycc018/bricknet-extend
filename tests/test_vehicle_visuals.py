"""Comparisons must be paired by prompt and attempt, including generator failures."""

from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments import vehicle_visuals as study


def fixture(mode):
    name = {"bricknet": "new40", "hybrid": "hybrid40", "guided": "guided40"}[mode]
    doc = json.loads((Path(study.__file__).parent / f"vehicle-{name}.example.json").read_text("utf8"))
    doc["manifest"].setdefault("generator", mode)
    return doc


class Comparison(unittest.TestCase):
    def test_offline_models_include_only_accepted_vehicles_and_require_exact_bytes(self):
        from hashlib import sha256
        from base64 import b64encode

        model = "0 body\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n"
        digest = sha256(model.encode()).hexdigest()
        selected = dict(id="01", status="DELIVERED", final_checks=13, final_sha256=digest)
        failed = dict(selected, status="STOPPED", final_checks=12, final_sha256="x")
        report = dict(
            manifests={"guided": {}, "bricknet": {}}, pairs=[dict(id="01", guided=selected, bricknet=failed)]
        )
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            study.page(report, folder, models={("guided", "01"): model, ("bricknet", "01"): "ignore"})
            html = (folder / "index.html").read_text("utf8")
            self.assertIn(b64encode(model.encode()).decode(), html)
            self.assertNotIn(b64encode(b"ignore").decode(), html)
            with self.assertRaisesRegex(ValueError, "装配"):
                study.page(report, folder, models={("guided", "01"): model + "0 changed"})
            self.assertEqual(html, (folder / "index.html").read_text("utf8"))

    def test_published_comparison_preserves_all_attempts_and_each_measured_score(self):
        file = Path(study.__file__).with_name("vehicle-visuals.example.json")
        report = json.loads(file.read_text("utf8"))
        modes = {"bricknet", "hybrid", "guided"}
        self.assertEqual(set(report["manifests"]), modes)
        self.assertEqual(len(report["pairs"]), 40)
        self.assertEqual(len({m["code"] for m in report["manifests"].values()}), 1)
        self.assertEqual(len({m["evaluation"] for m in report["manifests"].values()}), 1)
        for mode in sorted(modes):
            doc = fixture(mode)
            expected = study.index(doc, mode)
            self.assertEqual(report["manifests"][mode], doc["manifest"])
            self.assertEqual([p["id"] for p in report["pairs"]], list(expected))
            for p in report["pairs"]:
                item = p[mode]
                self.assertEqual({k: item[k] for k in expected[p["id"]]}, expected[p["id"]])
                self.assertTrue(all(p[k] == item[k] for k in ("prompt", "seed", "slot")))
                if study.eligible(item):
                    self.assertEqual(len({view["view"] for view in item["views"]}), 4)
                    self.assertTrue(all(type(d["matched"]) is bool for d in item["details"]))
                    if mode == "guided":
                        self.assertGreater(item["fixed"], 0)
                        self.assertGreaterEqual(item["attached"], 4)
                else:
                    self.assertFalse(set(item) & {"views", "details", "appearance", "body_color"})
            self.assertEqual(study.stats([p[mode] for p in report["pairs"]]), report["summary"][mode])
        self.assertEqual(sum(s["attempts"] for s in report["summary"].values()), 120)

    def test_prefabricated_evidence_does_not_change_the_mechanical_or_visual_totals(self):
        good = dict(status="PASS")
        a = dict(
            status="DELIVERED",
            original_checks=13,
            final_checks=13,
            tokens=342,
            appearance=good,
            body_color=good,
            details=[dict(matched=True)],
        )
        stats = study.stats([a, a | {"details": [dict(matched=False)]}, a | {"details": []}])
        self.assertEqual((stats["mechanical"], stats["both"]), (3, 3))
        self.assertEqual((stats["requested"], stats["matched"]), (2, 1))
        self.assertEqual(stats["complete"], 1)

    def test_attempts_and_raw_draws_cannot_get_out_of_sync(self):
        hybrid = fixture("hybrid")
        data = study.index(hybrid, "hybrid")
        self.assertEqual(list(data), [f"{n:02}" for n in range(1, 41)])
        self.assertEqual(sum(study.eligible(x) for x in data.values()), 19)
        self.assertEqual(sum("error" in x for x in data.values()), 21)
        for change in (
            {"slot": -1},
            {"tokens": 0},
            {"prompt": "wrong"},
            {"status": "STOPPED"},
            {"id": "../04"},
        ):
            altered = deepcopy(hybrid)
            altered["cases"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                study.index(altered, "hybrid")
        with self.assertRaises(ValueError):
            study.index(hybrid, "bricknet")
        with self.assertRaises(ValueError):
            study.index(hybrid | {"skipped": hybrid["skipped"][:-1] + hybrid["skipped"][:1]}, "hybrid")
        with self.assertRaises(ValueError):
            study.index(hybrid | {"skipped": []}, "hybrid")
        hybrid["manifest"]["archive_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            study.index(hybrid, "hybrid")

    def test_requires_matching_implementation_and_intact_assemblies(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            a, b = fixture("bricknet"), fixture("hybrid")
            for doc in (a, b):
                mode = doc["manifest"]["generator"]
                base = folder / mode
                base.mkdir()
                for name, obj in (("study", doc["manifest"]), ("results", doc)):
                    (base / f"{name}.json").write_text(json.dumps(obj), "utf8")
            args = folder / "bricknet", folder / "hybrid", folder / "out"
            b["manifest"]["code"] = "other"
            (args[1] / "study.json").write_text(json.dumps(b["manifest"]), "utf8")
            (args[1] / "results.json").write_text(json.dumps(b), "utf8")
            with self.assertRaisesRegex(ValueError, "版本"):
                study.run(*args)
            self.assertFalse(args[-1].exists())
            case = fixture("hybrid")["cases"][0]
            loc = args[1] / case["id"] / "C01" / "v1"
            loc.mkdir(parents=True)
            (loc / "model.ldr").write_text("corrupted", "utf8")
            with self.assertRaisesRegex(ValueError, "摘要"):
                study.model(args[1], case)

    def test_aggregate_does_not_turn_missing_evidence_or_unknown_into_pass(self):
        ok = dict(status="PASS")
        row = dict(
            status="DELIVERED", final_checks=13, original_checks=13, tokens=10, appearance=ok, body_color=ok
        )
        score = study.stats(
            [
                row,
                row | {"appearance": dict(status="UNKNOWN")},
                row | {"body_color": dict(status="FAIL")},
                dict(error="INVALID_SEQUENCE", tokens=77),
            ]
        )
        self.assertEqual(
            (score["attempts"], score["mechanical"], score["appearance"], score["color"], score["both"]),
            (4, 3, 2, 2, 1),
        )
        self.assertEqual(score["tokens"], 107)

    def test_offline_and_no_implicit_overwrite(self):
        with TemporaryDirectory() as d:
            base = Path(d)
            for mode in ("bricknet", "hybrid"):
                path = base / mode
                path.mkdir()
                doc = fixture(mode)
                doc["manifest"].update(code="shared", evaluation="shared")
                for key, obj in (("study", doc["manifest"]), ("results", doc)):
                    (path / f"{key}.json").write_text(json.dumps(obj), "utf8")

            def score(text, prompt, folder):
                return dict(
                    appearance=dict(status="UNKNOWN", code="MISSING_VISUAL_MODEL", reason="</script>"),
                    body_color=dict(status="PASS"),
                    views=[],
                )

            dest = base / "out"
            with (
                patch.object(study, "model", return_value="test"),
                patch.object(study, "downloads", return_value={}),
                patch.object(study, "evaluate", side_effect=score) as visual,
            ):
                report = study.run(base / "bricknet", base / "hybrid", dest)
                self.assertEqual(len(report["pairs"]), 40)
                self.assertEqual(report["summary"]["hybrid"]["attempts"], 40)
                self.assertEqual(visual.call_count, 21)
                self.assertEqual(report["summary"]["hybrid"]["both"], 0)
            html = (dest / "index.html").read_text("utf8")
            self.assertEqual(html.count("</script>"), 1)
            self.assertNotIn("https://", html)
            self.assertEqual(json.loads((dest / "results.json").read_text("utf8")), report)
            with self.assertRaises(ValueError):
                study.run(base / "bricknet", base / "hybrid", dest)


class Controls(unittest.TestCase):
    def test_all_injected_inputs_are_distinct_but_repeated_controls_are_not(self):
        archive = Path(study.__file__).with_name("vehicle-controls.example.json.gz")
        docs = json.loads(gzip.decompress(archive.read_bytes()))
        self.assertEqual([doc["manifest"]["offset"] for doc in docs], list(range(4)))
        self.assertEqual(len({doc["manifest"]["code"] for doc in docs}), 1)
        all_rows = [row for doc in docs for row in doc["cases"]]
        controls = [row for row in all_rows if row["fault"] == "CONTROL"]
        faults = [row for row in all_rows if row["fault"] != "CONTROL"]
        self.assertEqual((len(controls), len(faults)), (40, 160))
        self.assertEqual(len({row["source_sha256"] for row in controls}), 10)
        self.assertEqual(len({row["source_sha256"] for row in faults}), 160)
        self.assertTrue(all(row["original_checks"] == 13 and not row["operations"] for row in controls))
        self.assertTrue(
            all(row["original_checks"] < 13 and row["operations"] == [row["fault"]] for row in faults)
        )
        self.assertTrue(all(row["restored"] and row["final_checks"] == 13 for row in all_rows))
