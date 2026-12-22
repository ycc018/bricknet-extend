import csv
import unittest
from collections import Counter
from importlib.util import find_spec

import numpy as np

from experiments.phase1.cases import cases
from experiments.phase1.generated import SAMPLES
from experiments.phase1.run import improvements, summary
from experiments.phase5.audit import measure, verdict
from experiments.phase5.replay import collisions


class CalibrationTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("trimesh"), "复核网格需安装 trimesh")
    def test_winding_and_distance_on_a_closed_cube(self):
        import trimesh

        mesh = trimesh.creation.box(extents=[2, 2, 2]).triangles
        inside, d1 = measure(mesh, [0.25, 0, 0])
        outside, d2 = measure(mesh, [1.75, 0, 0])
        self.assertAlmostEqual(inside, 1)
        self.assertAlmostEqual(outside, 0)
        self.assertAlmostEqual(d1, 0.75)
        self.assertAlmostEqual(d2, 0.75)

    def test_audit_does_not_count_a_model_twice_or_treat_unknown_as_pass(self):
        checks = dict(wheel_count=dict(status="FAIL"), static_collision=dict(status="FAIL"),
                      retention=dict(status="UNKNOWN", code="JOINT_UNRESOLVED", evidence=[
                          dict(code="JOINT_UNRESOLVED", cause="NO_WHEEL_TARGET")]))
        row = verdict(checks)
        self.assertEqual(row["first_failure"], "static_collision")
        self.assertEqual(row["retention_details"], "NO_WHEEL_TARGET")
        self.assertEqual(row["without_retention"], "FAIL")
        checks["static_collision"]["status"] = checks["wheel_count"]["status"] = "PASS"
        self.assertEqual(verdict(checks)["status"], "UNKNOWN")
        self.assertEqual(verdict(checks)["without_retention"], "PASS")

    def test_reversal_maps_collision_indices_back_and_ignores_fits(self):
        checks = {"static_collision": {"evidence": [dict(status="FAIL", part_ids=[1, 4]),
                                                   dict(status="PASS", part_ids=[0, 2])]}}
        self.assertEqual(collisions(checks, reverse_count=7), {(2, 5)})

    def test_fifty_distinct_generated_models(self):
        with (SAMPLES / "index.csv").open(encoding="utf-8-sig") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([r["id"] for r in rows], [f"{i:02d}" for i in range(1, 51)])
        self.assertEqual({p.stem for p in SAMPLES.glob("*.ldr")}, {r["id"] for r in rows})
        self.assertEqual(list(Counter(r["prompt"] for r in rows).values()), [10] * 5)
        signatures = set()
        for r in rows:
            parts = [s.split() for s in (SAMPLES / (r["id"] + ".ldr")).read_text().splitlines()]
            self.assertEqual(len(parts), int(r["parts"]))
            xyz = np.array([p[2:5] for p in parts], dtype=float)
            distances = np.linalg.norm(xyz[:, None] - xyz[None, :], axis=2)
            pairs = distances[np.triu_indices(len(parts), 1)].round(2)
            signatures.add((tuple(sorted(p[14] for p in parts)), tuple(sorted(pairs))))
        self.assertEqual(len(signatures), 50)

    def test_split_and_identity(self):
        dev, test = cases("dev"), cases("test")
        for key in ("family", "ldr", "id"):
            self.assertTrue({r[key] for r in dev}.isdisjoint(r[key] for r in test))
        for split in (dev, test):
            self.assertEqual(len({r["id"] for r in split}), len(split))
            self.assertEqual(len({(r["ldr"], r["wheels"]) for r in split}), len(split))

    def test_unknown_is_separate_from_a_false_pass(self):
        results = [dict(expected=a, predicted=b, target_hit=a == b, elapsed_ms=1) for a, b in [
            ("FAIL", "FAIL"), ("FAIL", "PASS"), ("FAIL", "UNKNOWN"),
            ("PASS", "FAIL"), ("UNKNOWN", "FAIL"), ("UNKNOWN", "PASS")]]
        metrics = summary(results)
        self.assertEqual(metrics["false_pass"], 1)
        self.assertEqual(metrics["fault_unknown"], 1)
        self.assertEqual(metrics["review_pass"], 1)
        self.assertEqual(metrics["review_fail"], 1)
        self.assertAlmostEqual(metrics["precision"], 1 / 2)
        self.assertAlmostEqual(metrics["recall"], 1 / 3)
        self.assertAlmostEqual(metrics["f1"], 2 / 5)

    def test_reducing_missed_faults_cannot_hide_regressions(self):
        missed = dict(expected="FAIL", predicted="PASS", target_hit=False)
        valid = dict(expected="PASS", predicted="PASS", target_hit=True)
        hit = dict(missed, predicted="FAIL", target_hit=True)
        baseline = [missed, valid]
        self.assertEqual(improvements(baseline, baseline), 0)
        self.assertEqual(improvements([hit, valid], baseline), 1)
        self.assertEqual(improvements([dict(hit, target_hit=False), valid], baseline), -1)
        self.assertEqual(improvements([hit, dict(valid, predicted="FAIL")], baseline), -1)
        self.assertEqual(improvements([hit, dict(valid, target_hit=False)], baseline), -1)
