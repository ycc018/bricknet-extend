"""Validate the comparison before exposing the two axes of success in the offline report."""
from copy import deepcopy
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest

from experiments import rollback_review as review


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parents = review.read(Path(review.__file__).with_name("rollback-parents.example.json"))
        cls.suffixes = review.read(Path(review.__file__).with_name("rollback-suffix.example.json"))
        cls.gain = review.read(Path(review.__file__).with_name("rollback-estimates.example.json"))

    def test_complete_and_paired(self):
        report = review.compare(self.parents, self.suffixes, self.gain)
        self.assertEqual(len(report["rows"]), 22)
        total = report["summary"]
        self.assertEqual(total["tokens"], 333989)
        self.assertEqual(total["sampled"], 768)
        self.assertEqual(total["progress"], 65)
        self.assertEqual(total["direct"], 0)
        self.assertEqual(total["recovered"], 24)
        self.assertEqual(total["unique_models"], 22)
        self.assertEqual((total["parent"], total["suffix"], total["both"], total["either"]), (1, 5, 0, 6))
        self.assertEqual((total["supported"], total["changed"]), (18, 0))
        self.assertEqual((total["parent_reports"], total["suffix_reports"]), (27, 103))
        for row in report["rows"]:
            self.assertEqual([x["arm"] for x in row["choices"]], ["A", "B"])
            self.assertGreater(row["choices"][0]["keep"], row["choices"][1]["keep"])
            self.assertEqual(row["choices"][0]["n"], row["choices"][1]["n"])
            for c in row["choices"]:
                self.assertEqual(c["progress"], len(c["followups"]))
                self.assertEqual(c["n"], sum(c["results"].values()))
                self.assertEqual(c["tokens"], sum(t["tokens"] for t in c["trials"]))
                self.assertEqual(c["progress"], sum(t["hit"] for t in c["trials"]))
                self.assertEqual(sum(t["ok"] for t in c["trials"]),
                                 sum(f["status"] == "DELIVERED" for f in c["followups"]))
        self.assertEqual([sum(r["choices"][i]["trials"][0]["ok"] for r in report["rows"])
                          for i in range(2)], [1, 0])

    def test_reject_false_progress_repeated_ids_missing_draws_or_mixed_versions(self):
        for field, value in (
            ("seed", 0), ("tokens", 10000), ("id", "../02"), ("case", "wrong"), ("keep", 700),
            ("arm", "C"), ("source_sha256", "mismatch"), ("transition", "direct"),
            ("source", "wrong"), ("status", "DELIVERED"), ("scope", "rim"),
        ):
            doc = deepcopy(self.suffixes)
            doc["cases"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                review.compare(self.parents, doc, self.gain)
        for field in ("code", "evaluation", "archive", "scores"):
            doc = deepcopy(self.suffixes)
            doc["manifest"][field] = "wrong"
            with self.subTest(field=field), self.assertRaises(ValueError):
                review.compare(self.parents, doc, self.gain)
        with self.assertRaises(ValueError):
            review.compare(self.parents, self.suffixes | {"cases": self.suffixes["cases"][:-1]}, self.gain)
        gain = deepcopy(self.gain)
        gain["predictions"][0]["choices"][0]["cost"] = 0
        with self.assertRaises(ValueError):
            review.compare(self.parents, self.suffixes, gain)
        gain = deepcopy(self.gain)
        gain["predictions"][0]["choices"][0]["training"].append(gain["predictions"][0]["source"])
        with self.assertRaises(ValueError):
            review.compare(self.parents, self.suffixes, gain)

    def test_portable_output_needs_no_model_or_web_server(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            out = root / "回滚.html"
            report = review.compare(self.parents, self.suffixes, self.gain)
            report["rows"][0]["case"] = "</script><i>"
            review.page(report, out)
            src = out.read_text("utf8")
            self.assertEqual(src.count("</script>"), 2)
            self.assertNotIn("https://", src)
            self.assertNotIn("fetch(", src)
            data = json.loads(src.split('id="review" type="application/json">')[1].split("</script>")[0])
            self.assertEqual(data["summary"], report["summary"])
            with self.assertRaises(ValueError):
                review.page(report, out)
