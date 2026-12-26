"""Full reports for archived rollbacks must stay separate from the local progress flag."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class RollbackOutcomes(unittest.TestCase):
    def test_control_uses_each_parent_once_without_a_continuation(self):
        from experiments.rollback_outcomes import parents, inputs, run

        base = list(parents())
        self.assertEqual(len(base), 22)
        self.assertEqual(len({r["source"] for r in base}), 22)
        self.assertEqual(len({r["sha"] for r in base}), 22)
        index = {r["case"]: r["source"] for r in base}
        self.assertTrue(all(index[r["case"]] == r["source"] for r in inputs()))
        with TemporaryDirectory() as td:
            folder = Path(td) / "control"
            saved = run(folder, ids=["01"], control=True)
            self.assertEqual(saved["manifest"]["mode"], "parent")
            self.assertEqual(saved["cases"][0]["source_sha256"], base[0]["sha"])
            self.assertEqual(saved["cases"][0]["case"], base[0]["case"])
            self.assertNotIn("seed", saved["cases"][0])
            self.assertNotIn("初筛命中", (folder / "index.html").read_text("utf8"))
            with self.assertRaises(ValueError):
                run(folder, ids=["01"], resume=True)

    def test_inputs_pair_exact_record_and_cut_without_crediting_a_partial_report(self):
        from experiments.rollback_outcomes import inputs, transition

        rows = list(inputs())
        self.assertEqual(len(rows), 65)
        self.assertEqual(len({r["sha"] for r in rows}), 65)
        self.assertEqual(len({r["case"] for r in rows}), 15)
        self.assertEqual(len({(r["case"], r["arm"], r["seed"]) for r in rows}), 65)
        self.assertEqual([r["id"] for r in rows], [f"{i:02}" for i in range(1, 66)])
        base = dict(id="01", original_checks=12, final_checks=13, original="INCOMPLETE", final="ELIGIBLE")
        self.assertEqual(transition(base), "recovered")
        self.assertEqual(transition(base | dict(original_checks=13, original="ELIGIBLE")), "direct")
        self.assertEqual(transition(base | dict(final_checks=12, final="INCOMPLETE")), "incomplete")
        self.assertEqual(transition(base | dict(final_checks=11, final="FAILED")), "failed")
        with self.assertRaises(ValueError):
            transition(base | dict(original_checks=13))
        with self.assertRaises(ValueError):
            transition(base | dict(final_checks=12))

    def test_comparison_binds_the_original_and_the_resumed_measurement(self):
        from experiments.rollback_outcomes import run

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "小样"
            data = run(folder, ids=["01", "02"])
            self.assertEqual(data["summary"]["total_attempts"], 2)
            self.assertEqual(len(data["cases"]), 2)
            self.assertTrue((folder / "index.html").exists())
            self.assertTrue((folder / "results.csv").is_file())
            self.assertTrue((folder / "01/index.html").exists())
            self.assertFalse((folder / "03/index.html").exists())
            rollback = data["cases"][1]
            self.assertEqual(rollback["reverts"], 1)
            self.assertEqual(rollback["operations"], ["REFIT_AXLES"])
            self.assertEqual(rollback["final_sha256"], rollback["source_sha256"])
            self.assertEqual(rollback["version"], 1)
            self.assertEqual(rollback["status"], "STOPPED")
            self.assertEqual(data, run(folder, ids=["01", "02"], resume=True))
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "03"], resume=True)
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "02"])
            (folder / "originals/01.ldr").write_text("changed\n", encoding="utf8")
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "02"], resume=True)
            self.assertEqual((folder / "originals/01.ldr").read_text("utf8"), "changed\n")
