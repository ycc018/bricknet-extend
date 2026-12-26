import unittest


class ComparisonTests(unittest.TestCase):
    def test_leave_one_vehicle_out(self):
        from decision.evaluate_groups import evaluate
        outcome = evaluate(lambda text: len(text))
        self.assertEqual(len(outcome["predictions"]), 22)
        for row in outcome["predictions"]:
            self.assertEqual(2, len(row["choices"]))
            for cut in row["choices"]:
                self.assertNotIn(row["source"], cut["training"])
                self.assertLessEqual(cut["cost"], 640)
        self.assertLessEqual(outcome["supported"], 22)
