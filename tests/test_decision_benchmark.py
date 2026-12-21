import unittest

from test_decision_contract import MODELS


class Regression(unittest.TestCase):
    def test_benchmark_compares_same_cases_without_reusing_old_answers(self):
        from decision.benchmark import evaluate, summarize

        case = {"case": "truck", "group": "demo", "text": (MODELS / "n09-12203-0.path").read_text()}
        item = evaluate(case, 3)
        self.assertEqual((item["case"], item["trials"], item["accepted"]), ("truck", 3, 0))
        self.assertEqual(item["faults"], {"A4c": 4})
        self.assertEqual(item["stop"], "TRIAL_BUDGET")
        mix = [item, dict(item, case="copy", solutions=6, route="EXPAND", accepted=0, candidate="INCOMPLETE")]
        summary = summarize(mix)
        self.assertEqual(
            (
                summary["cases"],
                summary["groups"],
                summary["screened_cars"],
                summary["eligible_cars"],
                summary["trials"],
            ),
            (2, 1, 1, 0, 6),
        )
        with self.assertRaises(ValueError):
            summarize([item, item])
        with self.assertRaises(ValueError):
            summarize([dict(item, accepted=1)])
