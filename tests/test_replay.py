"""用合成记录校验离线比较，避免把复核结果用于选点。"""
import unittest
from fractions import Fraction

from decision import replay


def rows(arm, samples, start=0, case="s"):
    return [dict(case=case, arm=arm, seed=i + start, keep=6 if arm == "A" else 3,
                 hit=h, tokens=t) for i, (h, t) in enumerate(samples)]


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.data = rows("A", [(1, 2)] * 4 + [(0, 2)] * 6) + rows("B", [(1, 4)] * 5 + [(0, 4)] * 5)
        self.case = replay.group(self.data, cap=4)["s"]

    def test_different_objectives_same_data(self):
        once = replay.policies(self.case, budget=4)
        self.assertEqual((once["ratio"], once["rate"], once["cost"], once["budget"]), ("A", "B", "A", "B"))
        self.assertEqual(replay.policies(self.case, budget=6)["budget"], "A")
        self.assertEqual(replay.policies(self.case, budget=8)["budget"], "A")

    def test_exclude_same_seed_pairs_and_account_for_both_costs(self):
        # 种子 0 两个都成功，种子 1 两个都失败。跨种子恰有一个成功。
        data = rows("A", [(1, 1), (0, 2)]) + rows("B", [(1, 3), (0, 4)])
        case = replay.group(data, cap=4)["s"]
        ab, ba = replay.evaluate(case, budget=6)
        self.assertEqual((ab.success, ab.tokens), (1, 3))
        self.assertEqual((ba.success, ba.tokens), (Fraction(1, 2), Fraction(7, 2)))
        self.assertEqual(replay.score("random", ab, ba), replay.Metrics(Fraction(3, 4), Fraction(13, 4)))
        self.assertEqual(replay.evaluate(case, budget=8)[1], replay.Metrics(1, 4))
        with self.assertRaises(ValueError):
            replay.evaluate(case, budget=3)

    def test_no_observed_fix_is_not_positive_evidence(self):
        data = rows("A", [(0, 3), (0, 2)]) + rows("B", [(0, 1), (0, 2)])
        case = replay.group(data, cap=4)["s"]
        choices = replay.policies(case, budget=6)
        self.assertEqual([choices[k] for k in ("ratio", "rate", "budget", "cost")], ["A", "A", "A", "B"])
        self.assertEqual(choices["reason"], "no_progress")

    def test_invalid_or_leaking_records(self):
        for data in ([], self.data[:-1], self.data + self.data, self.data[:1] + self.data[-1:],
                     [dict(r, arm="X") for r in self.data], [dict(r, tokens=6) for r in self.data],
                     [dict(r, keep=3) for r in self.data],
                     [dict(self.data[0], keep=10)] + self.data[1:]):
            with self.assertRaises(ValueError):
                replay.group(data, cap=4)
        with self.assertRaises(ValueError):
            replay.check_split({"s": self.case}, {"s": self.case})
        with self.assertRaises(ValueError):
            replay.check_split({"s": self.case}, {"t": self.case})
        other = replay.group([dict(r, seed=r["seed"]+50) for r in self.data], cap=4)
        replay.check_split({"s": self.case}, other)
        with self.assertRaises(ValueError):
            replay.check_split({"s": self.case}, replay.group([dict(r, seed=r["seed"]+50,
                keep=r["keep"]+1) for r in self.data], cap=4))

    def test_reproduce_held_out_summary(self):
        fit, test = replay.example()
        self.assertEqual((len(fit), len(test)), (10, 10))
        replay.check_split(fit, test)
        for split, totals in ((fit, (240, 23, 102591)), (test, (240, 17, 104243))):
            rows = [r for c in split.values() for r in c.a + c.b]
            self.assertEqual((len(rows), sum(r.progress for r in rows), sum(r.tokens for r in rows)), totals)
        detail = replay.compare(fit, test, 1280)
        for policy in replay.POLICIES:
            self.assertEqual(replay.average(detail, policy).success, Fraction(3, 22))
        for policy, cost in (("ratio", 827.21), ("rate", 824.96), ("A", 822.35), ("random", 838.41)):
            self.assertAlmostEqual(float(replay.average(detail, policy).tokens), cost, places=2)
        for budget in (640, 960, 1280):
            methods = [replay.policies(c, budget=budget) for c in fit.values()]
            self.assertEqual(sum(p["ratio"] != p["rate"] for p in methods), 2)
            self.assertTrue(all(p["budget"] == p["ratio"] for p in methods))
            self.assertEqual(sum(p["reason"] == "no_progress" for p in methods), 2)
            for key, case in fit.items():
                p = replay.policies(case, budget=budget)
                if p["ratio"] != p["rate"]:
                    self.assertEqual(sum(r.progress for r in case.a), sum(r.progress for r in case.b), key)
