"""独立检查对照表的划分与分母，用最初冻结的概率逐条打分。"""
import unittest
from collections import Counter
from math import log
from statistics import mean

from decision import probability as p
from decision import probability_study as s


class InitialPredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.past, cls.old = s.old_data()
        cls.x = s.profiles(s.read(s.HERE / "probability.new.csv"))
        cls.initial = s.read(s.HERE / "probability.initial.csv")

    def test_splits_and_original_predictions(self):
        self.assertEqual((len(self.old), sum(int(r["hit"]) for r in self.old)), (768, 65))
        self.assertEqual((len(self.past), len(self.x), len(self.initial)), (44, 24, 24))
        self.assertEqual(len({t.profile.group for t in self.past}), 10)
        self.assertEqual(len({t.group for t in self.x}), 11)
        self.assertFalse({t.profile.case for t in self.past} & {t.case for t in self.x})
        self.assertFalse({t.profile.group for t in self.past} & {t.group for t in self.x})
        expected = s.predict(self.past, self.x)
        for r, t in zip(self.initial, self.x):
            self.assertEqual((r["case"], r["arm"], int(r["keep"])), (t.case, t.arm, t.keep))
            for method in p.METHODS:
                self.assertAlmostEqual(expected[t.case, t.arm][method], float(r[method]), places=6)

    def test_fresh_results_measured_once_and_scored_per_attempt(self):
        y = s.read(s.HERE / "probability.observations.csv")
        lookup = {(r["case"], r["arm"]): r for r in self.initial}
        keys = {(r["case"], r["arm"], int(r["seed"])) for r in y}
        self.assertEqual((len(y), len(keys)), (288, 288))
        self.assertFalse({int(r["seed"]) for r in y} & {int(r["seed"]) for r in self.old})
        self.assertEqual(Counter((c, arm) for c, arm, _ in keys), {key: 12 for key in lookup})
        self.assertEqual(len({seed for _, _, seed in keys}), 12)
        results = s.summarize(self.x, y)
        pred = {k: {m: float(row[m]) for m in p.METHODS} for k, row in lookup.items()}
        for m in p.METHODS:
            metrics = s.score(results, pred, m)
            pairs = [(float(lookup[r["case"], r["arm"]][m]), int(r["hit"])) for r in y]
            self.assertAlmostEqual(metrics.brier, mean((q - hit)**2 for q, hit in pairs))
            self.assertAlmostEqual(metrics.log_loss, mean(-log(q if hit else 1 - q) for q, hit in pairs))
            self.assertAlmostEqual(metrics.observed, mean(hit for q, hit in pairs))
