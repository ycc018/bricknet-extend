"""从卡丁车装配重新计算，不在运行时读取预存的实验答案。"""

import json
import unittest
from pathlib import Path

from decision.repairability import RepairStudy
from verifier import verify

ROOT = Path(__file__).resolve().parents[1]
KART = (ROOT / "tests/models/n10-12101-0.path").read_text(encoding="utf-8")
TRUCK = (ROOT / "tests/models/n09-12203-0.path").read_text(encoding="utf-8")


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from repair.search import search

        cls.full = search(KART, budget=500)

    def test_two_routes_complete_and_full_trace(self):
        res = self.full
        self.assertTrue(res.complete)
        self.assertEqual(len(res.solutions), 9)
        self.assertEqual([v["category"] for v in res.findings], ["A4a", "A4a"])
        self.assertEqual([v["parts"] for v in res.findings], [[7, 14], [9, 12]])
        self.assertTrue(all(len(v["sources"]) == 3 for v in res.findings))
        self.assertEqual(len(res.trials), 295)
        for name, space, screened in (("REPLACE_TYRE", 80, 1), ("MOVE_SUPPORT", 7055, 8)):
            r = res.routes[name]
            self.assertEqual((r["space"], r["screened"], r["done"]), (space, screened, True))
            self.assertEqual(r["tried"] + r["pruned"], space)
        self.assertTrue(all(s.report["status"] == "UNKNOWN" for s in res.solutions))
        self.assertTrue(all(s.metrics["rotation_pass"] == 4 for s in res.solutions))
        self.assertEqual(len({s.ldr for s in res.solutions}), 9)
        json.dumps(res.summary(), allow_nan=False)

    def test_policy_compares_changes_spacing_and_supports(self):
        picks = self.full.picks()
        best, original, small = (picks[k].metrics for k in ("preferred", "original_tyres", "minimal_change"))
        self.assertEqual(best["touched"], [7, 9, 12, 14])
        self.assertAlmostEqual(best["min_gap_ldu"], 1.999, places=2)
        self.assertEqual(best["stud_loss"], 0)
        self.assertEqual(best["tyres"], ["50951"] * 4)
        self.assertEqual(original["touched"], [5, 6, 7, 8, 9])
        self.assertEqual(original["stud_loss"], 2)
        self.assertEqual(original["yaw_changes"], 0)
        self.assertEqual(small, best)
        self.assertAlmostEqual(best["max_depth_ldu"], 0.007, places=2)
        self.assertAlmostEqual(best["peak_rotation_ldu"], 0.154, places=2)
        self.assertEqual(best["prefix"], 7)
        # The former two-tyre variant now exceeds the rigid-pair threshold.
        self.assertEqual(self.full.trials[56]["remaining"], [[7, 14], [9, 12]])
        self.assertFalse(self.full.trials[56]["screen"])

    def test_new_collisions_block_and_original_is_untouched(self):
        from decision.mechanical_probes import _decode, stud_move

        tree = RepairStudy(KART).tree
        # Different connector indices can decode to the same world pose.
        witness = _decode(stud_move(tree, 10, (8, 3, 90)))[1]
        sample = next(
            x
            for x in self.full.trials
            if len(x["actions"]) == 1
            for e in x["actions"]
            if e["step"] == 10
            and e["kind"] == "stud"
            and _decode(stud_move(tree, 10, tuple(e["new"])))[1] == witness
        )
        self.assertEqual(sample["remaining"], [])
        self.assertEqual(sample["introduced"], [[0, 10]])
        self.assertFalse(sample["screen"])
        self.assertEqual(self.full.original, RepairStudy(KART).ldr)

    def test_early_budget_visits_both_and_cannot_claim_exhaustion(self):
        from repair.search import search

        r = search(KART, budget=2)
        self.assertFalse(r.complete)
        self.assertEqual([v["tried"] for v in r.routes.values()], [1, 1])
        self.assertEqual(len(r.trials), 2)
        self.assertFalse(any(x["done"] for x in r.routes.values()))
        self.assertFalse(search(KART, budget=0).complete)
        with self.assertRaises(ValueError):
            search(KART, budget=-1)

    def test_user_constraints_and_authorized_guard_deletion(self):
        from repair.search import search

        r = search(KART, budget=500, keep_tyres=True, min_studs=True, expand=False)
        self.assertEqual(r.solutions, [])
        self.assertNotIn("REPLACE_TYRE", r.routes)
        r = search(KART, budget=100, protected=[5, 10, 7, 9])
        self.assertEqual(r.solutions, [])
        self.assertTrue(r.complete)
        self.assertNotIn("MOVE_SUPPORT", r.routes)
        with self.assertRaises(ValueError):
            search(TRUCK, budget=1, removable=[1])
        with self.assertRaises(ValueError):
            search(TRUCK, budget=1, removable=[6], protected=[6])
        r = search(TRUCK, budget=100, removable=[6, 9])
        deletion = r.picks()["preferred"]
        self.assertEqual(deletion.metrics["route"], "REMOVE_GUARD")
        self.assertEqual(deletion.metrics["touched"], [6, 9])
        self.assertEqual(len(deletion.ldr.splitlines()), len(r.original.splitlines()) - 2)
        self.assertEqual(verify(deletion.ldr, required_wheels=4)["status"], deletion.report["status"])

    def test_missing_mesh_never_becomes_a_success(self):
        from unittest.mock import patch

        from repair.search import search

        with patch.object(RepairStudy, "_conflicts", side_effect=FileNotFoundError("mesh")):
            res = search(KART, budget=4)
        self.assertFalse(res.complete)
        self.assertEqual(res.solutions, [])
        self.assertEqual(res.stop_reason, "MISSING_MESH")


class FaultTests(unittest.TestCase):
    def test_two_independent_mounts_must_be_combined_before_budget_runs_out(self):
        from repair.search import search

        path = ROOT / "decision" / "mechanical.models.jsonl"
        known = {"c00-3607-1": "MOVE_GUARD", "c03-3821-0": "MOVE_SUPPORT"}
        for case in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
            if case["case"] in known:
                with self.subTest(case=case["case"]):
                    r = search(case["text"], budget=100)
                    self.assertLessEqual(len(r.trials), 100)
                    self.assertTrue(
                        any(s.metrics["route"] == known[case["case"]] for s in r.solutions), r.routes
                    )

    def test_diagonal_stud_is_legal_and_keeps_orientation_phase(self):
        from decision.mechanical_probes import stud_options
        from decision.repairability import _stud_edits

        path = ROOT / "decision" / "mechanical.models.jsonl"
        case = next(
            r
            for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            if r["case"] == "c07-3907-0"
        )
        study = RepairStudy(case["text"])
        opts = stud_options(study.tree, 11)
        self.assertIn((0, 1, 45), opts)
        self.assertTrue(all(edit.new[2] % 90 == 45 for edit in _stud_edits(study.tree, 11)))

    def test_expansion_does_not_construct_poses_when_edit_bound_is_impossible(self):
        from unittest.mock import patch

        from repair.search import search

        path = ROOT / "decision" / "mechanical.models.jsonl"
        case = next(
            r
            for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            if r["case"] == "c00-3607-0"
        )
        with patch("repair.search._stud_edits", side_effect=AssertionError("too early")):
            result = search(case["text"], budget=5)
        self.assertEqual(result.solutions, [])
        self.assertEqual(result.trials, [])
        self.assertGreater(result.routes["EXPAND"]["lower_bound"], 2)

    def test_bounded_expansion_finds_mixed_subtree_edits(self):
        from repair.search import search

        path = ROOT / "decision" / "mechanical.models.jsonl"
        case = next(
            r
            for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            if r["case"] == "c06-3607-0"
        )
        result = search(case["text"], budget=40)
        self.assertTrue(result.solutions, result.summary().get("excluded"))
        self.assertEqual(result.solutions[0].metrics["route"], "EXPAND")
        self.assertEqual(result.solutions[0].metrics["changes"], 2)
        self.assertEqual(result.solutions[0].metrics["touched"], [5, 18, 19, 20])
        self.assertLessEqual(len(result.trials), 40)
        self.assertFalse(result.complete)
        self.assertEqual(result.stop_reason, "EXPANDED_WITNESS")
        self.assertTrue(
            all(5 not in x.metrics["touched"] for x in search(case["text"], protected=[5], budget=15).solutions)
        )

    def test_joint_edits_only_run_as_fallback(self):
        from repair.search import search

        self.assertNotIn("EXPAND", search(KART, budget=2).routes)
        self.assertNotIn("EXPAND", search(TRUCK, budget=80, expand=False).routes)
        result = search(TRUCK, budget=60)
        self.assertEqual(len(result.trials), len({str(x["actions"]) for x in result.trials}))
        self.assertLessEqual(len(result.trials), 60)
        self.assertFalse(any(a["kind"] == "delete" for t in result.trials for a in t["actions"]))
        self.assertIn("EXPAND", result.routes)

    def test_contact_roles(self):
        from repair.search import contact_category

        for tyres, guards, rims, expected in (
            (2, 0, 0, "A4a"),
            (1, 1, 0, "A4b"),
            (0, 2, 0, "A4c"),
            (0, 0, 0, "A4d"),
            (0, 0, 2, "A4e"),
            (1, 0, 1, "A4f"),
        ):
            self.assertEqual(contact_category(tyres, guards, rims), expected)
