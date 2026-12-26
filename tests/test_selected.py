"""The offline demo must reconstruct exact archived samples, never generate substitutes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class Selected(unittest.TestCase):
    def test_archives_reproduce_the_four_originals_without_a_generator(self):
        from experiments import selected
        from pipeline.dashboard import _origin_groups

        with patch("generators.bricknet._draw", side_effect=AssertionError("unexpected inference")):
            for key, count, added in (("01", 37, 7), ("18", 40, 15), ("35", 41, 9), ("37", 35, 10)):
                item = selected.restore(key)
                source = item["ldr"]
                self.assertEqual(len(source.splitlines()), count)
                row = dict(cid="C01", version=1, parts=count)
                result = dict(input_files=[item["filename"]], prompt=item["prompt"])
                info = _origin_groups(result, row, source)
                self.assertEqual(info["base"], list(range(20)))
                self.assertEqual(len(info["neural"]), added)
                self.assertIn(key, info["archive"])
                self.assertIsNone(_origin_groups(result, row, source.replace("1 ", "1  ", 1)))
                self.assertIsNone(_origin_groups(result | {"prompt": "other"}, row, source))
                self.assertIsNone(_origin_groups(result, row | {"version": 2}, source))
                self.assertIsNone(_origin_groups(result | {"input_files": ["copy.ldr"]}, row, source))
        for key in ("02", "0", "../01", None):
            with self.assertRaises(ValueError):
                selected.restore(key)

    def test_missing_or_modified_inputs_cannot_be_labelled_as_an_archived_car(self):
        from experiments import selected
        from pipeline.dashboard import _origin_groups

        item = selected.restore("35")
        row = dict(cid="C01", version=1, parts=41)
        result = dict(input_files=[item["filename"]], prompt=item["prompt"])
        with patch("experiments.selected.restore", side_effect=FileNotFoundError("not installed")):
            self.assertIsNone(_origin_groups(result, row, item["ldr"]))
        with patch("generators.hybrid.assemble", return_value={"ldr": "0 wrong"}):
            with self.assertRaises(ValueError):
                selected.restore("35")

    def test_offline_one_case_saves_a_real_new_report_without_counting_generation(self):
        from experiments import selected

        with TemporaryDirectory() as tmp, patch("generators.bricknet._network", side_effect=AssertionError):
            out = Path(tmp) / "新目录"
            args = ["--out", str(out), "--case", "35", "--no-visual"]
            self.assertEqual(selected.main(args), 0)
            data = json.loads((out / "35/decision.json").read_text("utf8"))
            self.assertEqual(data["status"], "DELIVERED")
            self.assertEqual(data["used"]["tokens"], 0)
            self.assertEqual(data["generations"], [])
            self.assertEqual(len(data["reports"]), 1)
            self.assertEqual(data["accepted"][0]["outcome"], "ELIGIBLE")
            self.assertEqual((out / "35/accepted/C01-v1.ldr").read_text("utf8"), selected.restore("35")["ldr"])
            self.assertTrue((out / "index.html").is_file())
            self.assertIn("新描述组", (out / "35/index.html").read_text("utf8"))
            self.assertIn("白色警车", (out / "index.html").read_text("utf8"))
            self.assertIn("归档复验", (out / "index.html").read_text("utf8"))
            original = (out / "35/decision.json").read_bytes()
            self.assertNotEqual(selected.main(args), 0)
            self.assertEqual(original, (out / "35/decision.json").read_bytes())
