"""The published rollback study can be rescored without a GPU or private files."""
import unittest

from decision.rescore import samples, score


class ReplayTests(unittest.TestCase):
    def test_ledger_matches_published_trials(self):
        rows = list(samples())
        self.assertEqual(768, len(rows))
        self.assertEqual(22, len({r["case"] for r in rows}))
        self.assertEqual(228, sum(r["truncated"] for r in rows))
        self.assertEqual(len(rows), len({(r["case"], r["arm"], r["seed"]) for r in rows}))

    def test_no_credit_for_truncation_or_broken_sequence(self):
        self.assertEqual("NO_EOS", score(None, {"truncated": True, "tokens": 640, "suffix": ""}))
        row = next(iter(samples()))
        self.assertEqual("INVALID_SEQUENCE", score(
            {"sequence": row["original"]}, dict(row, suffix="illegal", truncated=False)
        ))
