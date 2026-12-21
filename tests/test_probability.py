"""第一次回退的预测与同位置更新。"""
import unittest
from dataclasses import replace
from math import isclose

from decision import probability as p
from decision.gain import Batch


def profile(car="new", group="new", arm="A", keep=9, **kwargs):
    defaults = dict(parts=20, tyres=1, rims=2, collisions=2, duplicates=0, mechanism_fail=0)
    defaults.update(kwargs)
    return p.Profile(car, group, arm, keep=keep, **defaults)


def past(car, arm, keep, hits, attempts=12, **kwargs):
    return p.History(profile(car, car, arm, keep, **kwargs), attempts, hits)


class ProbabilityTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            past("x", "A", 9, 3), past("x", "B", 5, 1),
            past("y", "A", 8, 0), past("y", "B", 4, 2),
        ]

    def test_no_history_is_not_impossibility(self):
        for model in p.METHODS:
            self.assertIsNone(p.forecast([], profile(), model))
            self.assertIsNone(p.forecast(self.rows, profile(family="other-settings"), model))
            extra = [past("new", "A", 9, 12, family="other-settings")]
            self.assertEqual(p.forecast(self.rows + extra, profile(), model),
                             p.forecast(self.rows, profile(), model))
        out = p.update(None, 8, [], context="v1", keep=9, cap=640)
        self.assertEqual((out.probability, out.reason), (None, "no_evidence"))
        record = Batch("v1", 640, 9, 17, 2, 0, 845)
        out = p.update(None, 8, [record], context="v1", keep=9, cap=640)
        self.assertEqual((out.probability, out.reason), (0, "local_frequency"))

    def test_first_probability_and_bayes_update(self):
        self.assertEqual(p.forecast(self.rows, profile(), "pooled"), 6/48)
        self.assertEqual(p.forecast(self.rows, profile(), "role"), 3/24)
        self.assertEqual(p.forecast(self.rows[:2], profile(), "role"), 3/12)
        self.assertEqual(p.forecast(self.rows[:2], profile(arm="B"), "role"), 1/12)
        row = Batch("v1", 640, 9, 2, 1, 0, 100)
        history = [replace(row, context="old"), replace(row, cap=320), replace(row, keep=5)]
        for extra, expected, reason in (([], .1, "borrowed"), ([row], 1/11, "updated"),
                                         ([row, replace(row, seed=3, progress=1)], 2/12, "updated")):
            out = p.update(.1, 10, history + extra, context="v1", keep=9, cap=640)
            self.assertEqual((out.probability, out.attempts, out.reason), (expected, len(extra), reason))
        with self.assertRaises(ValueError):
            p.update(.1, 10, [row, row], context="v1", keep=9, cap=640)
        for prob, k in ((-1, 1), (float("nan"), 1), (.5, 0), (1, 1), (0, 1), (1.1, 1), (.5, True)):
            with self.assertRaises(ValueError):
                p.update(prob, k, [], context="v1", keep=9, cap=640)

    def test_guard_against_leakage_and_duplicate_or_invalid_data(self):
        for model in p.METHODS:
            with self.assertRaises(ValueError):
                p.forecast(self.rows, profile(car="x", group="other"), model)
            with self.assertRaises(ValueError):
                p.forecast(self.rows, profile(car="held-out", group="x"), model)
            with self.assertRaises(ValueError):
                p.forecast(self.rows + self.rows[:1], profile(), model)
        for arg in ({"parts": 5}, {"keep": 0}, {"tyres": 5}, {"rims": -1}, {"collisions": 0},
                    {"arm": "xx"}, {"tyres": 2, "rims": 2, "keep": 3}):
            with self.assertRaises(ValueError):
                profile(**arg)
        with self.assertRaises(ValueError):
            past("x", "A", 5, 20)
        with self.assertRaises(ValueError):
            p.forecast(self.rows, profile(), "untested")
        with self.assertRaises(ValueError):
            p.History(profile(), 1, 2)

    def test_predictions_are_interior_and_fit_does_not_depend_on_record_order(self):
        for method in p.METHODS:
            a = p.forecast(self.rows, profile(), method)
            b = p.forecast(self.rows[::-1], profile(), method)
            self.assertTrue(0 < a < 1 and isclose(a, b, abs_tol=1e-10))
            for k in (0, 12):
                pred = p.forecast([past("x", "A", 4, k)], profile(), method)
                self.assertTrue(0 < pred < 1)

    def test_probability_by_prefix_is_hand_checkable(self):
        items = self.rows[:2]
        a = p.forecast(items, profile(), "distance")
        self.assertAlmostEqual(a, (3 + 1/9) / (12 + 12/9))
        # A and B retain different numbers of tyres and rims, all before the repair.
        items = [past("x", "A", 9, 6, tyres=3, rims=3), past("x", "B", 6, 0, tyres=0, rims=0)]
        low = p.forecast(items, profile(tyres=0, rims=0), "wheels")
        high = p.forecast(items, profile(tyres=3, rims=3), "wheels")
        self.assertGreater(high, low)
        self.assertLess(high, .5)
        self.assertGreater(low, 0)
