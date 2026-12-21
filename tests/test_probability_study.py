"""新描述外推和下一次结果的评分，含截断和失败。"""
from math import log
import unittest

from decision import probability as p
from decision import probability_study as study


def car(name, group, arm="A", keep=5):
    return p.Profile(name, group, arm, keep, 21, 1, 1, 4, 0, 0)


class StudyTests(unittest.TestCase):
    def test_brier_and_log_loss_use_all_attempts_and_macro_weights(self):
        result = study.errors([(0.1, 1, 4), (0.5, 1, 2)])
        self.assertAlmostEqual(result.brier, ((.9**2 + 3*.1**2)/4 + .25)/2)
        self.assertAlmostEqual(result.log_loss, ((-log(.1)-3*log(.9))/4 - log(.5))/2)
        self.assertEqual(result.predicted, .3)
        self.assertEqual(result.observed, .375)
        with self.assertRaises(ValueError):
            study.errors([])

    def test_held_out_group_uses_no_siblings(self):
        rows = [p.History(car("x", "g1"), 12, 9), p.History(car("sibling", "g1"), 12, 8),
                p.History(car("y", "g2"), 20, 3)]
        preds = study.leave_groups(rows, ("pooled",))
        self.assertEqual(preds["x", "A"]["pooled"], .15)
        self.assertEqual(preds["sibling", "A"]["pooled"], .15)
        self.assertEqual(preds["y", "A"]["pooled"], 17/24)
        altered = [p.History(rows[0].profile, 12, 0)] + rows[1:]
        self.assertEqual(study.leave_groups(altered, ("pooled",))["x", "A"], preds["x", "A"])

    def test_record_identity_and_duplicate_guard(self):
        x = [car("x", "g1"), car("x", "g1", "B", 2)]
        y = [dict(case="x", arm=r.arm, keep=r.keep, seed=s, hit=s%2) for r in x for s in (1, 2)]
        self.assertEqual([(z.attempts, z.hits) for z in study.summarize(x, y)], [(2, 1), (2, 1)])
        for bad in [y + y[:1], y[:-1], [dict(y[0], keep=1)] + y[1:], [dict(y[0], hit=2)] + y[1:]]:
            with self.assertRaises(ValueError):
                study.summarize(x, bad)

    def test_first_attempt_rate_and_tie(self):
        x = [car("x", "g1"), car("x", "g1", "B", 2)]
        obs = [p.History(x[0], 10, 0), p.History(x[1], 10, 3)]
        preds = {("x", "A"): {"m": .18}, ("x", "B"): {"m": .2}}
        self.assertEqual(study.choose_score(obs, preds, "m"), (.3, 0))
        self.assertEqual(study.choose_score(obs, preds, "A"), (0, 1))
        self.assertEqual(study.choose_score(obs, preds, "random"), (.15, .5))
        preds["x", "A"]["m"] = .2
        self.assertEqual(study.choose_score(obs, preds, "m"), (0, 1))

    def test_unchanged_car_after_failures_and_stop_after_success(self):
        reference = {(s, a): {"m": .2} for s in ("x", "y") for a in "AB"}
        outcomes = [dict(case=s, arm=a, seed=i, hit=int(i == 3 if a == "A" else i == 1))
                    for s in ("x", "y") for a in "AB" for i in range(1, 6)]
        entries = study.failure_rows(outcomes[::-1], reference, "m", 2, 8)
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(r == (.16, 1, 1) for r in entries))
        self.assertEqual(study.failure_rows(outcomes, reference, "m", 3, 8), [])
        for invalid in (-1, 10):
            with self.assertRaises(ValueError):
                study.failure_rows(outcomes, reference, "m", invalid, 8)
