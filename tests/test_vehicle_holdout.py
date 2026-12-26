"""Keep the post-development prompts and seeds separate from vehicle development runs."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments import fresh_vehicles as study


def _failed(net, tok, items, seed, *, cap):
    return [
        item | dict(seed=seed, slot=i, cap=cap, tokens=cap, params=study.PARAMS,
                    paid=0, truncated=True, continuation="unfinished")
        for i, item in enumerate(items)
    ]


class Holdout(unittest.TestCase):
    def test_prompts_and_seeds_are_disjoint_but_modes_aligned(self):
        from experiments.vehicle_cohorts import cohort
        from requirements_parser import body_color
        from requirements_parser.details import _references
        from generators.builder import describe

        dev, other = cohort("dev"), cohort("holdout")
        self.assertTrue(set(dev.prompts).isdisjoint(other.prompts))
        self.assertTrue({s for s, _ in dev.draws}.isdisjoint(s for s, _ in other.draws))
        self.assertEqual(list(dev.draws), list(study.DRAWS))
        self.assertEqual(len(other.draws), 10)
        self.assertEqual(len(other.prompts), 5)
        self.assertEqual(len(set(other.labels)), 5)
        self.assertEqual([body_color(p) for p in other.prompts], ["yellow", "green", "blue", "white", "red"])
        self.assertEqual([describe(p)[0] for p in other.prompts], ["car", "pickup", "kart", "police", "sport"])
        self.assertEqual(set().union(*[set(_references(p)) for p in other.prompts]),
                         {"seat", "steering", "lightbar", "bed", "screen", "roof", "spoiler"})
        with self.assertRaises(ValueError):
            cohort("unrecognized")
        with patch.object(study, "_draw", _failed):
            for options in ({}, dict(hybrid=True), dict(guided=True)):
                samples = list(study.generate(None, None, cohort="holdout", **options))
                self.assertEqual(len(samples), 40)
                self.assertEqual([s["seed"] for s in samples], [s for s, _ in other.draws for i in range(4)])
                self.assertEqual(study._validate(samples, cohort="holdout", **options), samples)
                with self.assertRaises(ValueError):
                    study._validate(samples, **options)

    def test_never_mix_cohorts_on_disk_or_in_denominators(self):
        with TemporaryDirectory() as td, patch.object(study, "_draw", _failed):
            root = Path(td)
            raw = root / "transfer.jsonl.gz"
            study.save(raw, study.generate(None, None, cohort="holdout"), cohort="holdout")
            with self.assertRaises(ValueError):
                study.read_draws(raw)
            data = study.run(root / "result", data=raw, cohort="holdout")
            self.assertEqual(data["manifest"]["cohort"], "holdout")
            self.assertEqual(data["summary"]["total_attempts"], 40)
            self.assertEqual(data["manifest"]["prompts"][0], data["skipped"][0]["prompt"])
            self.assertEqual(data["manifest"]["seeds"][0], data["skipped"][0]["seed"])
            self.assertEqual(data["summary"]["decode_errors"], {"NO_EOS": 40})
            with self.assertRaises(ValueError):
                study.run(root / "result", data=raw, resume=True)

    def test_index_verifies_the_new_archive_and_refuses_to_pool_unequal_prompts(self):
        from experiments import vehicle_visuals as comparison
        from experiments.vehicle_cohorts import Cohort, HOLDOUT

        with TemporaryDirectory() as td, patch.object(study, "_draw", _failed):
            root = Path(td)
            free, hybrid = root / "free", root / "hybrid"
            source = root / "free.gz"
            study.save(source, study.generate(None, None, cohort="holdout"), cohort="holdout")
            result = study.run(free, data=source, cohort="holdout")
            with patch.object(Cohort, "archive", return_value=source):
                self.assertEqual(len(comparison.index(result, "bricknet")), 40)
                other = result | {"manifest": result["manifest"] | {"cohort": "dev"}}
                with self.assertRaises(ValueError):
                    comparison.index(other, "bricknet")
            source2 = root / "dev.gz"
            study.save(source2, study.generate(None, None, hybrid=True), hybrid=True)
            study.run(hybrid, data=source2, hybrid=True)
            with self.assertRaisesRegex(ValueError, "设置不同"):
                comparison.run(free, hybrid, root / "out")
            self.assertFalse((root / "out").exists())
            self.assertEqual(result["manifest"]["prompts"], list(HOLDOUT.prompts))
            comparison.page(dict(manifests={"bricknet": result["manifest"]}, pairs=[]), root)
            self.assertIn("白色警车", (root / "index.html").read_text("utf8"))
            self.assertNotIn("蓝色小车", (root / "index.html").read_text("utf8"))
