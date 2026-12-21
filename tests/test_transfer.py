"""只拿旧车估计、新车验证。与主实验使用不同观测。"""
from fractions import Fraction
import unittest

from decision.gain import Batch
from decision.replay import Case, average, evaluate
from decision import transfer as t


def group(keep, results):
    return tuple(Batch("c01", 640, keep, i, 1, h, v) for i, (h, v) in enumerate(results))


class TransferTests(unittest.TestCase):
    def test_limit_changes_when_eos_is_seen(self):
        c = Case(group(8, [(1, 320), (1, 321), (0, 640)]), group(6, [(1, 610), (1, 350), (0, 640)]))
        obj = t.censor(c, 320)
        self.assertEqual([x.progress for x in obj.a], [1, 0, 0])
        self.assertEqual([x.tokens for x in obj.a], [320, 320, 320])
        self.assertEqual(obj.b, c.b)
        self.assertEqual([x.cap for x in obj.a], [320, 320, 320])
        self.assertEqual(c.a[-1].tokens, 640)
        self.assertEqual(t.censor(c, 640), c)
        self.assertEqual(evaluate(obj, budget=960)[0].success, evaluate(obj, budget=960)[1].success)
        for cap in (0, 641):
            with self.assertRaises(ValueError):
                t.censor(c, cap)

    def test_exclude_same_caption_and_weight_by_distances(self):
        c = Case(group(8, [(1, 320), (1, 321)]), group(6, [(1, 610), (0, 350)]))
        other = Case(group(8, [(0, 5), (0, 6)]), group(6, [(0, 7), (0, 15)]))
        fit = {"c01-1-0": c, "c00-1-1": other}
        sizes = {"c00-1-0": 10, "c01-1-0": 10, "c00-1-1": 10}
        # 匹配位置权重 1，另一个位置权重 1/5。只有第一条在 320 以内通过。
        p, cost = t.predict("c00-1-0", 8, 320, fit, sizes)
        self.assertEqual(p, Fraction(5, 12))
        self.assertEqual(cost, 320)
        with self.assertRaises(ValueError):
            t.predict("c00-1-0", 8, 320, {"c00-1-1": c}, sizes)
        with self.assertRaises(ValueError):
            t.forecast(fit, sizes, {"c01-1-0": (8, 6)}, 640)
        with self.assertRaises(ValueError):
            t.compare(fit, {"c00-1-0": other}, sizes, 640)

    def test_strict_conflict_or_tie(self):
        x = t.choices((Fraction(2, 5), 200), (Fraction(1, 2), 400))
        self.assertEqual((x["ratio"], x["rate"], x["cost"]), ("A", "B", "A"))
        y = t.choices((Fraction(1, 5), 200), (Fraction(1, 5), 200))
        self.assertEqual((y["ratio"], y["rate"], y["cost"]), ("A", "A", "A"))

    def test_actual_unseen_versions_and_disagreements(self):
        fit, test, sizes = t.example()
        self.assertEqual((len(fit), len(test), len(sizes)), (10, 12, 22))
        self.assertFalse(set(fit) & set(test))
        for cap, different in ((640, 0), (320, 10)):
            pred, results = t.compare(fit, test, sizes, cap)
            self.assertEqual(sum(z["ratio"] != z["rate"] for z in pred.values()), different)
            expected = {640: (15.28, 841.29, 843.38, 843.38), 320: (14.65, 705.04, 718.47, 705.04)}
            chance, *costs = expected[cap]
            for policy, tokens in zip(("A", "rate", "ratio"), costs):
                score = average(results, policy)
                self.assertAlmostEqual(float(100 * score.success), chance, places=2)
                self.assertAlmostEqual(float(score.tokens), tokens, places=2)
            for name, scores in results.items():
                self.assertEqual(len({m.success for m in scores.values()}), 1)
                self.assertTrue(all(0 < m.tokens <= cap + 640 for m in scores.values()))
                if cap == 320:
                    self.assertEqual(scores["ratio"], scores["A"], name)
