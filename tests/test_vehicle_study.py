"""Ensure that the benchmark includes every input, including failures."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class Study(unittest.TestCase):
    def test_all_fifty_sources_are_available(self):
        from experiments.vehicle_study import sources

        x = sources()
        self.assertEqual(list(x), [f"{i:02}" for i in range(1, 51)])
        self.assertTrue(all(row["path"].is_file() and row["prompt"] for row in x.values()))

    def test_trials_are_paired_reproducible_and_resumable(self):
        from experiments.vehicle_study import run

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "test"
            result = run(folder, ids=["01", "11"])
            self.assertEqual(result["summary"]["n"], 2)
            self.assertEqual(result["summary"]["original_pass"], 0)
            self.assertEqual(result["summary"]["final_pass"], 1)
            self.assertEqual(result["summary"]["original_passed_items"], 12)
            self.assertEqual(result["summary"]["final_passed_items"], 18)
            self.assertEqual(len(result["cases"][0]["final_sha256"]), 64)
            self.assertNotEqual(result["cases"][0]["source_sha256"], result["cases"][0]["final_sha256"])
            self.assertEqual(result["cases"][1]["source_sha256"], result["cases"][1]["final_sha256"])
            self.assertEqual(result["manifest"]["ids"], ["01", "11"])
            html = (folder / "index.html").read_text(encoding="utf8")
            self.assertIn("01/index.html", html)
            self.assertIn("11/index.html", html)
            self.assertNotIn("https://", html)
            self.assertTrue((folder / "01" / "index.html").is_file())
            self.assertEqual(result["cases"][0]["operations"], ["REFIT_AXLES"])
            self.assertEqual(result["cases"][1]["status"], "STOPPED")
            self.assertEqual(result["cases"][1]["operations"], [])
            self.assertEqual(result["cases"][0]["final_checks"], 13)
            self.assertEqual(result["cases"][1]["original_checks"], result["cases"][1]["final_checks"])
            self.assertEqual(result, run(folder, ids=["01", "11"], resume=True))
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "11"])
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "01"], resume=True)
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "11"], resume=True, trials=8)
            (folder / "11" / "C01/v1/model.ldr").write_text("0 tampered")
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "11"], resume=True)
