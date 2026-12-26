"""Count distinct diagnosed inputs, not findings or attempted fixes."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments import fault_review as review


class FaultReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev, cls.holdout, cls.controls = review.examples()

    def test_counts_match_sources_and_keep_denominators_separate(self):
        data = review.compare(self.dev, self.holdout, self.controls)
        rows, controlled = data["draws"], data["controls"]
        self.assertEqual(len(rows), 240)
        self.assertEqual(sum(r["before"] is not None for r in rows), 145)
        self.assertEqual(sum(bool(r["codes"]) for r in rows), 72)
        self.assertEqual(sum(r["after"] == 13 for r in rows), 72)
        self.assertEqual(sum("A4d" in r["codes"] for r in rows), 66)
        self.assertEqual(len({c for r in rows for c in r["codes"]}), 9)
        self.assertEqual(len(data["rules"]), 30)
        self.assertEqual(len(data["operators"]), 10)
        self.assertEqual(sum(r["fault"] != "CONTROL" for r in controlled), 160)
        self.assertEqual(sum(r["restored"] and r["after"] == 13 for r in controlled), 200)
        self.assertEqual(len({r["source"] for r in controlled if r["fault"] == "CONTROL"}), 10)
        self.assertTrue(any(not r["codes"] and r["before"] == 12 for r in rows))
        self.assertTrue(any(r["reverts"] and r["operations"] for r in rows))

    def test_bad_pairs_and_invalid_aggregates_fail_closed(self):
        for key, bad in [("id", "../01"), ("slot", 2), ("prompt", "other"), ("seed", 0),
                         ("diagnoses", ["D6"]), ("diagnoses", ["B1", "B1"]),
                         ("operations", ["FAKE"]), ("final_checks", 13), ("original_checks", -1)]:
            altered = deepcopy(self.dev)
            altered["pairs"][0]["bricknet"][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                review.compare(altered, self.holdout, self.controls)
        for change in ("summary", "archive", "order", "missing", "error"):
            altered = deepcopy(self.dev)
            if change == "summary":
                altered["summary"]["bricknet"]["assembled"] = 40
            if change == "archive":
                altered["manifests"]["guided"]["archive_sha256"] = "x"
            if change == "order":
                altered["pairs"].reverse()
            if change == "missing":
                altered["pairs"].pop()
            if change == "error":
                next(r["bricknet"] for r in altered["pairs"] if "error" in r["bricknet"])["diagnoses"] = ["B1"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                review.compare(altered, self.holdout, self.controls)

    def test_wrong_control_group_or_outcome_is_not_evidence(self):
        for key, bad in (("expected_action", False), ("fault", "ADD_WHEEL"),
                         ("id", "51"), ("source_sha256", "bad"), ("restored", "yes")):
            groups = deepcopy(self.controls)
            groups[0]["cases"][1][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                review.compare(self.dev, self.holdout, groups)
        with self.assertRaises(ValueError):
            review.compare(self.dev, self.holdout, self.controls[:3])
        with self.assertRaises(ValueError):
            review.compare(self.dev, self.holdout, [self.controls[1], *self.controls[1:]])

    def test_html_is_portable_safe_and_exclusive(self):
        report = review.compare(self.dev, self.holdout, self.controls)
        report["draws"][0]["label"] = "</script><bad>"
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "离线" / "诊断.html"
            review.page(report, out)
            content = out.read_text("utf-8")
            self.assertNotIn("</script><bad>", content)
            doc = json.loads(content.split('id="records" type="application/json">')[1].split("</script>")[0])
            self.assertEqual(doc, report)
            with self.assertRaises(ValueError):
                review.page(report, out)
            self.assertEqual(out.read_text("utf-8"), content)
