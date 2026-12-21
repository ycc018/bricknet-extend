"""同一故障的续写位置比较。除真实样例外，不加载模型。"""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from decision import gain


def batch(keep, progress, tokens, *, count=10, seed=1, context="car-v1", cap=640):
    return gain.Batch(context, cap, keep, seed, count, progress, tokens)


def select(history, keeps=(16, 15, 14), **kwargs):
    options = dict(context="car-v1", cap=640, max_keep=16, min_batches=1)
    options.update(kwargs)
    return gain.choose_rollback(keeps, history, **options)


class GainTests(unittest.TestCase):
    def test_real_history_selects_15_without_seeing_future_batches(self):
        output = io.StringIO()
        with redirect_stdout(output):
            gain.main([])
        result = json.loads(output.getvalue())
        self.assertEqual((result["selected"], result["reason"]), (15, "ranked"))
        self.assertEqual(result["need_data"], [13])
        self.assertEqual(result["excluded"], [22])
        self.assertEqual([r["keep"] for r in result["ranking"]], [15, 14, 16])
        self.assertEqual(result["ranking"][0]["progress"], 28)
        self.assertAlmostEqual(result["ranking"][0]["per_1000"], 28000 / 22042, places=5)
        self.assertEqual(result["ranking"][0]["attempts"], 64)
        with redirect_stdout(io.StringIO()) as limited:
            gain.main(["--remaining-tokens", "639"])
        self.assertIsNone(json.loads(limited.getvalue())["selected"])

    def test_rank_actual_scopes_and_static_cuts(self):
        import bricknet as bn
        from decision.rollback import scope_options, static_plan
        from verifier import verify
        text = (Path(__file__).parent / "models/t0.8_10.path").read_text(encoding="utf-8")
        ldr = bn.graph_to_ldr(bn.tree_to_graph(bn.parse_sample(text).tree))
        report = verify(ldr, required_wheels=4)
        plan = static_plan(text, ldr, report)
        options = scope_options(text, ldr, report)
        keep = [o.keep for o in options if o.can_rollback]
        self.assertEqual(keep, [16, 15])
        cut = gain.example_plan(text)
        self.assertEqual((cut.max_keep, cut.candidates), (plan.max_keep, plan.candidates))
        with self.assertRaises(ValueError):
            gain.example_plan(text.replace("yellow", "red"))
        result = select([batch(16, 1, 2000), batch(15, 5, 2500)], keep)
        self.assertEqual(plan.prefix(result.selected), options[1].prefix())

    def test_a_confirmed_fix_is_different_from_an_unknown_or_a_regression(self):
        before = {"collision": "FAIL", "rotation": "PASS", "retention": "UNKNOWN"}
        cleared = dict(before, collision="PASS")
        self.assertTrue(gain.screen_passed(before, cleared, target="collision"))
        for after in (None, {}, before, dict(cleared, collision="UNKNOWN"),
                      dict(cleared, collision="SKIPPED"), dict(cleared, rotation="FAIL"),
                      dict(cleared, rotation="UNKNOWN"), dict(cleared, retention="FAIL"),
                      {"collision": "PASS"}, dict(cleared, other="FAIL")):
            with self.subTest(after=after):
                self.assertFalse(gain.screen_passed(before, after, target="collision"))
        with self.assertRaises(ValueError):
            gain.screen_passed(before, cleared, target="retention")
        with self.assertRaises(ValueError):
            gain.screen_passed(before, dict(cleared, retention="unknown"), target="collision")

    def test_one_attempt_and_token_limited_search_can_disagree(self):
        history = [batch(16, 4, 2000), batch(15, 5, 4000)]
        by_token = select(history, (16, 15))
        self.assertEqual(by_token.selected, 16)
        self.assertEqual(by_token.reason, "ranked")
        self.assertEqual(by_token.ranking[0].per_1000, 2.0)
        self.assertEqual(by_token.ranking[0].rate, 0.4)
        self.assertEqual(by_token.ranking[0].mean_tokens, 200)
        self.assertEqual(select(history, (16, 15), objective="one_try").selected, 15)

    def test_pool_totals_include_invalid_draws_and_do_not_average_rates(self):
        history = [batch(16, 1, 100, count=1), batch(16, 0, 1900, count=9, seed=2),
                   batch(15, 2, 2000)]
        result = select(history)
        self.assertEqual(result.selected, 15)
        self.assertEqual(result.ranking[-1].per_1000, 0.5)
        self.assertEqual(result.ranking[-1].rate, 0.1)
        self.assertEqual(result.ranking[-1].attempts, 10)

    def test_same_prefix_once_and_locked_or_empty_prefix_never_selected(self):
        history = [batch(15, 2, 2000), batch(22, 10, 1000)]
        result = select(history, [0, 22, 15, 15])
        self.assertEqual(result.selected, 15)
        self.assertEqual(len(result.ranking), 1)
        self.assertEqual(result.excluded, (22, 0))
        self.assertEqual(select(history, [0, 22]).reason, "no_feasible_cut")

    def test_no_credit_from_another_version_or_generation_cap(self):
        history = [batch(16, 9, 1000, context="car-v2"), batch(16, 8, 900, cap=1200),
                   batch(15, 1, 1000)]
        result = select(history)
        self.assertEqual(result.selected, 15)
        self.assertEqual(result.need_data, (16, 14))

    def test_require_history_distinguish_known_zero_from_unknown(self):
        result = select([], min_batches=2)
        self.assertEqual((result.reason, result.selected), ("need_data", None))
        self.assertEqual(result.need_data, (16, 15, 14))
        few = select([batch(15, 1, 100)], min_batches=2)
        self.assertEqual(few.reason, "need_data")
        none = select([batch(k, 0, 100) for k in (16, 15, 14)])
        self.assertEqual((none.reason, none.selected), ("no_progress", None))
        self.assertEqual(len(none.ranking), 3)
        mixed = select([batch(15, 0, 100)])
        self.assertEqual((mixed.reason, mixed.selected), ("need_data", None))

    def test_do_not_commit_an_attempt_by_budgeting_its_mean(self):
        history = [batch(16, 4, 1000)]
        self.assertEqual(select(history, remaining_tokens=639).reason, "budget")
        self.assertIsNone(select(history, remaining_tokens=639).selected)
        self.assertEqual(select(history, remaining_tokens=640).selected, 16)
        self.assertIsNone(select(history, can_continue=False).selected)

    def test_tied_evidence_prefers_more_retained_parts(self):
        history = [batch(k, 3, 1300) for k in (14, 15, 16)]
        for mode in ("per_token", "one_try"):
            self.assertEqual(select(history, [14, 16, 15], objective=mode).selected, 16)

    def test_cold_start_separates_probing_from_a_score_based_choice(self):
        # 双轴例的两种平移可分别保留 1、3 件，不能将手工修好的结果当生成历史。
        def axle(rows, **kw):
            return select(rows, [1, 3], max_keep=9, min_batches=2, **kw)

        self.assertIsNone(axle([]).selected)
        self.assertEqual(axle([]).probe, 3)
        self.assertEqual(axle([batch(3, 0, 600)]).probe, 1)
        self.assertEqual(axle([batch(3, 0, 600), batch(1, 0, 600)]).probe, 3)
        self.assertIsNone(axle([], can_continue=False).probe)
        self.assertIsNone(axle([], remaining_tokens=5).probe)
        enough = [batch(3, 1, 1000), batch(3, 1, 950, seed=2)]
        self.assertEqual(axle(enough).selected, 3)
        self.assertIsNone(axle(enough).probe)
        self.assertIsNone(select([batch(3, 0, 1000)], [3]).probe)
        self.assertIsNone(select([], [0, 22]).probe)

    def test_duplicate_batch_and_invalid_data_are_rejected(self):
        one = batch(15, 2, 1200)
        with self.assertRaises(ValueError):
            select([one, one])
        for k, n, tokens in ((0, 0, 10), (True, 0, 10), (15, 11, 20), (16, -1, 9),
                             (16, True, 10), (16, 1, 0), (16, 2, 6401), (15, 1, 9)):
            with self.subTest(k=k, n=n, tokens=tokens), self.assertRaises(ValueError):
                batch(k, n, tokens)
        for bad in (dict(min_batches=0), dict(objective="bad"), dict(remaining_tokens=-2),
                    dict(cap=0), dict(max_keep=-1), dict(context=" "), dict(can_continue="no")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                select([one], **bad)
        for k in (False, 15.0, -3):
            with self.subTest(keep=k), self.assertRaises(ValueError):
                select([one], [k])
