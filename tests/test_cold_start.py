from pathlib import Path
import unittest

from decision import cold_start as cold
from decision import probability as p
from decision.probability_study import old_data, read, HERE

CAR = (Path(__file__).parent / "models/n09-12203-0.path").read_text(encoding="utf-8")
TEXT = "A short green four-wheel delivery truck with an open cargo bed."


class ColdStartTests(unittest.TestCase):
    def test_original_only_matches_two_pre_recorded_forecasts(self):
        current = cold.estimate(CAR, TEXT, family=p.EXPERIMENT)
        self.assertEqual((current["attempts"], current["reason"]), (0, "different_settings"))
        result = cold.estimate(CAR, TEXT, family=p.EXPERIMENT, replay=True)
        self.assertEqual((result["cars"], result["attempts"], result["hits"]), (22, 768, 65))
        self.assertEqual(result["local_attempts"], 0)
        a, b = result["positions"]
        self.assertEqual([(v["arm"], v["keep"], v["tyres"], v["rims"]) for v in (a, b)],
                         [("A", 6, 2, 2), ("B", 1, 0, 0)])
        self.assertAlmostEqual(a["structure"], .17620351265, places=6)
        self.assertAlmostEqual(b["structure"], .05786725474, places=6)
        self.assertAlmostEqual(a["role"], 41/384)
        self.assertAlmostEqual(b["role"], 24/384)

    def test_no_evidence_leaves_a_probability_unknown_but_keeps_feasible_cuts(self):
        for method in (dict(family=p.EXPERIMENT, use_history=False), dict(family="unseen-settings")):
            result = cold.estimate(CAR, TEXT, **method)
            self.assertEqual(result["attempts"], 0)
            self.assertEqual([row["keep"] for row in result["positions"]], [6, 1])
            for r in result["positions"]:
                self.assertTrue(all(r[m] is None for m in p.METHODS))

    def test_reject_inappropriate_input_before_scoring(self):
        for text, caption in (("garbage", TEXT), (CAR, " "), (CAR.splitlines()[0]+"\n", TEXT)):
            with self.assertRaises(ValueError):
                cold.estimate(text, caption, family=p.EXPERIMENT)

    def test_prefix_can_already_pass_screen_with_no_prior_or_more_parts(self):
        text = (Path(__file__).parent / "models/n07-12401-0.path").read_text(encoding="utf-8")
        result = cold.estimate(text, "A miniature gray sports car with four black rubber tires.",
                               family=p.EXPERIMENT, use_history=False)
        self.assertEqual([v["keep"] for v in result["positions"]], [24, 21])
        self.assertTrue(all(v["prefix_screen_passed"] for v in result["positions"]))
        self.assertTrue(all(v["structure"] is None for v in result["positions"]))
        truck = cold.estimate(CAR, TEXT, family=p.EXPERIMENT, use_history=False)
        self.assertFalse(any(v["prefix_screen_passed"] for v in truck["positions"]))

    def test_remove_same_caption_and_matching_shape_independently(self):
        h, _ = old_data()
        info = read(HERE / "probability.sources.csv")
        caption = "  " + info[0]["caption"].upper() + "   "
        ref = cold.comparable(h, info, caption, info[1]["shape"])
        self.assertEqual(len(ref), sum(1 for r in h if r.profile.group != info[0]["group"]
                                      and r.profile.case != info[1]["case"]))
        self.assertTrue(len(ref) < len(h))
        self.assertFalse(any(r.profile.group == info[0]["group"] or r.profile.case == info[1]["case"]
                             for r in ref))
        with self.assertRaises(ValueError):
            cold.comparable(h, info[:-1], caption, "different")
