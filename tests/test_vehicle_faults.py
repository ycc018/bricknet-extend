"""The controlled study must not leak the answer to the repair planner."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class ControlledFaults(unittest.TestCase):
    def test_all_four_wheel_positions_appear_once_per_variant(self):
        from experiments.vehicle_faults import samples

        batch = [list(samples(offset=i)) for i in range(4)]
        for matched in zip(*batch, strict=True):
            n = 1 if matched[0]["fault"] == "CONTROL" else 4
            self.assertEqual(len({r["ldr"] for r in matched}), n)
        for bad in (-1, 4, True):
            with self.assertRaises(ValueError):
                list(samples(offset=bad))

    def test_tilt_may_lift_the_opposite_intact_wheel(self):
        from experiments.vehicle_faults import run

        with TemporaryDirectory() as tmp:
            result = run(Path(tmp) / "sport", ids=["50"])
            row = result["cases"][0]
            self.assertIn("D1b", row["diagnoses"])
            self.assertIn("D2", row["diagnoses"])
            self.assertEqual(row["operations"], ["ADD_TYRE"])
            self.assertTrue(row["restored"])
            self.assertEqual(row["final_checks"], 13)

    def test_ambiguous_or_missing_tilt_evidence_must_not_authorize_tyre(self):
        from experiments.vehicle_faults import samples
        from repair.mechanical import propose

        report = {
            "results": [
                {"check": "parse", "status": "PASS"},
                {
                    "check": "stability",
                    "status": "FAIL",
                    "code": "EXCESSIVE_TILT",
                    "evidence": [{"settled": True}],
                },
                {
                    "check": "wheel_count",
                    "status": "PASS",
                    "evidence": [{"part_ids": [6, 7, 13, 14], "observed": 4, "expected": 4}],
                },
                {
                    "check": "rotation",
                    "status": "PASS",
                    "evidence": [
                        {"shaft_ids": [5], "wheel_ids": [6, 7], "tyre_ids": [15]},
                        {"shaft_ids": [12], "wheel_ids": [13, 14], "tyre_ids": [16, 17]},
                    ],
                },
                {
                    "check": "ground_contact",
                    "status": "FAIL",
                    "evidence": [
                        {"wheel_id": 6, "surface_id": 15, "status": "PASS", "code": "OK"},
                        {"wheel_id": 7, "surface_id": 7, "status": "PASS", "code": "OK"},
                        {"wheel_id": 13, "surface_id": 16, "status": "FAIL", "code": "WHEEL_LIFTED"},
                        {"wheel_id": 14, "surface_id": 17, "status": "PASS", "code": "OK"},
                    ],
                },
            ]
        }
        model = {"ldr": list(samples())[-1]["ldr"], "report": report}
        self.assertEqual(propose(model).action, "ADD_TYRE")
        tilt = report["results"][1]
        tilt["evidence"][0]["settled"] = False
        self.assertIsNone(propose(model))
        tilt["evidence"][0]["settled"] = True
        contact = report["results"][-1]["evidence"]
        contact[2]["surface_id"] = 17
        self.assertIsNone(propose(model))
        contact[2]["surface_id"] = 16
        contact.pop(1)
        self.assertIsNone(propose(model))

    def test_matched_chassis_and_distinct_single_edits(self):
        from experiments.vehicle_faults import samples, same_parts

        batch = list(samples())
        self.assertEqual(len(batch), 50)
        self.assertEqual(len({row["id"] for row in batch}), 50)
        self.assertEqual(len({row["reference"] for row in batch}), 10)
        self.assertEqual(len({row["prompt"] for row in batch}), 5)
        for start in range(0, 50, 5):
            group = batch[start : start + 5]
            self.assertEqual(
                [row["fault"] for row in group],
                ["CONTROL", "REPLACE_BEARING", "DEDUPLICATE", "ADD_WHEEL", "ADD_TYRE"],
            )
            self.assertEqual(len({row["prompt"] for row in group}), 1)
            self.assertEqual(len({row["reference"] for row in group}), 1)
            base = group[0]["ldr"]
            self.assertEqual(group[0]["reference"], base)
            self.assertEqual(
                [len(row["ldr"].splitlines()) - len(base.splitlines()) for row in group], [0, 0, 1, -2, -1]
            )
            self.assertTrue(same_parts(base, "\n".join(reversed(base.splitlines()))))
            for row in group[1:]:
                self.assertFalse(same_parts(base, row["ldr"]))
            self.assertEqual(group[1]["ldr"].replace("32064b.dat", "3700.dat"), base)
            for n in (3, 4):
                self.assertEqual(group[n]["ldr"].count("3483.dat"), 3)
            self.assertEqual(group[3]["ldr"].count("3482.dat"), 3)
            self.assertEqual(group[4]["ldr"].count("3482.dat"), 4)

    def test_real_control_and_repair_evaluate_separately_and_resume(self):
        from experiments.vehicle_faults import run

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "study"
            result = run(folder, ids=["01", "04"])
            self.assertEqual(result["summary"]["original_pass"], 1)
            self.assertEqual(result["summary"]["final_pass"], 2)
            self.assertEqual(result["cases"][0]["operations"], [])
            self.assertEqual(result["cases"][1]["operations"], ["ADD_WHEEL"])
            self.assertTrue(all(row["restored"] for row in result["cases"]))
            self.assertTrue(all(row["expected_action"] for row in result["cases"]))
            self.assertEqual(result["summary"]["reports"], 3)
            self.assertIn("ADD_WHEEL", (folder / "results.csv").read_text("utf8"))
            self.assertIn("故障", (folder / "index.html").read_text("utf8"))
            self.assertEqual(run(folder, ids=["01", "04"], resume=True), result)
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "02"], resume=True)
            with self.assertRaises(ValueError):
                run(folder, ids=["01", "04"])
