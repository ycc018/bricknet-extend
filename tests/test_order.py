"""两处回退的预算决策，逐条枚举比对解析结果。"""
from fractions import Fraction
from itertools import product
import unittest

from decision.gain import Batch, choose_rollback
from decision.order import plan_pair


def samples(keep, results, cap=400):
    return [Batch("v1", cap, keep, i, 1, h, cost)
            for i, (h, cost) in enumerate(results)]


def plan(rows, budget, **overrides):
    args = dict(context="v1", max_keep=15, cap=400, remaining_tokens=budget)
    args.update(overrides)
    return plan_pair([14, 15], rows, **args)


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.a = samples(15, [(1, 200)] * 4 + [(0, 200)] * 6)
        self.b = samples(14, [(1, 400)] * 5 + [(0, 400)] * 5)
        self.rows = self.a + self.b

    def test_one_attempt_and_two_attempts_disagree(self):
        once = plan(self.rows, 400)
        self.assertEqual((once.reason, once.selected), ("ranked", 14))
        self.assertEqual(once.orders[0].success, Fraction(1, 2))
        self.assertEqual(once.orders[0].continue_probability, 0)
        both = plan(self.rows, 800)
        self.assertEqual((both.reason, both.selected), ("ranked", 15))
        ab, ba = both.orders
        self.assertEqual((ab.first, ab.second), (15, 14))
        self.assertEqual((ab.success, ba.success), (Fraction(7, 10),) * 2)
        self.assertEqual((ab.expected_tokens, ba.expected_tokens), (440, 500))

    def test_failure_cost_exactly_at_the_budget_boundary(self):
        self.assertEqual(plan(self.rows, 599).selected, 14)
        result = plan(self.rows, 600)
        self.assertEqual(result.selected, 15)
        self.assertEqual(result.orders[0].continue_probability, Fraction(3, 5))
        self.assertEqual(result.orders[1].continue_probability, 0)

    def test_equal_marginal_success_and_cost_but_only_one_has_cheap_failures(self):
        rows = samples(15, [(1, 40), (0, 400)]) + samples(14, [(0, 40), (1, 400)])
        first, second = plan(rows, 440).orders
        self.assertEqual((first.first, first.success), (14, Fraction(3, 4)))
        self.assertEqual(second.success, Fraction(1, 2))
        self.assertEqual(plan(rows, 800).selected, 15)

    def test_aggregate_counts_only_when_sufficient(self):
        rows = [Batch("v1", 400, 15, 0, 10, 4, 2000), Batch("v1", 400, 14, 0, 10, 5, 4000)]
        self.assertEqual(plan(rows, 400, min_batches=1).selected, 14)
        self.assertEqual(plan(rows, 800, min_batches=1).selected, 15)
        with self.assertRaisesRegex(ValueError, "逐次"):
            plan(rows, 600, min_batches=1)

    def test_stops_before_recommending_infeasible_or_unsupported_plans(self):
        for rows, budget, kwargs, reason in (
            (self.rows, 399, {}, "budget"), (self.rows, 400, {"can_continue": False}, "unavailable"),
            (self.a, 800, {}, "need_data"), (self.rows, 800, {"min_batches": 11}, "need_data"),
            (self.rows, 800, {"context": "different"}, "need_data"),
            (self.rows, 800, {"cap": 399}, "need_data"),
            (self.rows, 800, {"max_keep": 14}, "no_feasible_pair"),
            (self.a[4:] + self.b[5:], 800, {}, "no_progress")
        ):
            result = plan(rows, budget, **kwargs)
            self.assertEqual((result.reason, result.selected), (reason, None))
        with self.assertRaises(ValueError):
            plan(self.rows + self.a, 800)
        for invalid in (None, -1, True, 0.5):
            with self.assertRaises(ValueError):
                plan(self.rows, invalid)
        for keeps in ([15, 15], [15], [15, 14, 13]):
            with self.assertRaises(ValueError):
                plan_pair(keeps, [], context="v1", max_keep=15, cap=400, remaining_tokens=800)

    def test_enumerate_all_small_empirical_distributions(self):
        # 每种方案有两次独立观测，各自可能成功或失败，花费 1 或 2。
        distributions = list(product(product((0, 1), (1, 2)), repeat=2))
        for a, b in product(distributions, repeat=2):
            data = samples(15, a, 2) + samples(14, b, 2)
            for budget in (2, 3, 4):
                result = plan(iter(data), budget, cap=2)
                if not any(r.progress for r in data):
                    self.assertEqual(result.reason, "no_progress")
                    continue
                for order in result.orders:
                    first, second = (a, b) if order.first == 15 else (b, a)
                    success = cost = advance = 0
                    for (h, t), (k, u) in product(first, second):
                        retry = not h and budget - t >= 2
                        success += h or (retry and k)
                        cost += t + retry * u
                        advance += retry
                    self.assertEqual((order.success, order.expected_tokens, order.continue_probability),
                                     tuple(Fraction(n, 4) for n in (success, cost, advance)))
                self.assertEqual(result.selected, max(result.orders, key=lambda x: (
                    x.success, -x.expected_tokens, x.first)).first)
                if budget == 4:
                    ratio = choose_rollback([15, 14], data, context="v1", cap=2, max_keep=15)
                    self.assertEqual(result.selected, ratio.selected)
