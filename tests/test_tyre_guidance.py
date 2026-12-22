"""首件由当前的装配和报告导出。旧实验的指定动作仅作为对照。"""
from copy import deepcopy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import bricknet as bn
from verifier import verify
from decision import mechanical_probes as probes
from decision import mechanical_study
from decision import tyre_guidance as guide
from decision.repairability import RepairStudy


def inputs(tree, tolerance=1.0):
    # Controlled examples from the original 1 LDU study.
    text, ldr = probes._decode(tree)
    return text, ldr, guide._verify(ldr, tolerance)


class TyreGuidanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truck, cls.kart = probes.examples()
        cls.kart_input = inputs(cls.kart)
        cls.models = {x["case"]: x["text"] for x in mechanical_study.load_models()}

    def test_first_step_comes_from_earliest_collision_and_mesh_check(self):
        text, ldr, report = self.kart_input
        unsorted = deepcopy(report)
        unsorted["checks"]["static_collision"]["collisions"].reverse()
        d = guide.plan_tyre(text, ldr, unsorted)
        self.assertEqual((d["status"], d["keep"], d["rim"]), ("local_repair", 12, 11))
        self.assertEqual(d["first_conflicts"], [[9, 12]])
        self.assertEqual(d["original"], "51011")
        self.assertEqual(d["selected"], "50951")
        candidates = {row["stem"]: row for row in d["options"]}
        self.assertEqual(set(candidates), {"50951", "51011", "92409"})
        self.assertEqual([s for s, r in candidates.items() if r["clear"]], ["50951"])
        for stem, radius, depth in (("50951", 19., .918), ("51011", 22., 2.839), ("92409", 22., 2.840)):
            row = candidates[stem]
            self.assertAlmostEqual(row["radius_ldu"], radius, delta=.01)
            self.assertAlmostEqual(row["depth_ldu"], depth, delta=.001)
        self.assertEqual(candidates["50951"]["remaining"], [[7, 14]])
        self.assertEqual(d["first_action"], "m tyre 6 30x11 | black\nl fixed g in b a\n")
        self.assertTrue(d["repaired_text"].startswith(d["guided_prefix"]))
        self.assertEqual(d["guided_prefix"], "".join(text.splitlines(keepends=True)[:23])+d["first_action"])
        self.assertEqual(d["edits"], [(12, "50951"), (14, "50951")])
        new = bn.parse_sample(d["repaired_text"]).tree
        self.assertEqual(new, probes.retyre(self.kart, {12: "50951", 14: "50951"}))
        checks = inputs(new)[2]["checks"]
        self.assertEqual(checks["static_collision"]["status"], "PASS")
        self.assertEqual(d["mechanism"], "UNKNOWN")
        self.assertEqual(d["mechanism"], checks["mechanism"]["status"])

    def test_advance_to_second_fault_then_stop(self):
        one = probes.retyre(self.kart, {12: "50951"})
        plan = guide.plan_tyre(*inputs(one))
        self.assertEqual((plan["keep"], plan["rim"], plan["first_conflicts"]), (14, 13, [[7, 14]]))
        self.assertEqual(plan["edits"], [(14, "50951")])
        done = guide.plan_tyre(*inputs(bn.parse_sample(plan["repaired_text"]).tree))
        self.assertEqual(done["status"], "no_conflict")
        self.assertIsNone(done["first_action"])

    def test_other_car_chooses_another_tyre_but_cannot_certify_entire_car(self):
        tree = bn.parse_sample(self.models["n01-12007-0"]).tree
        result = guide.plan_tyre(*inputs(tree))
        self.assertEqual((result["keep"], result["selected"]), (9, "59895"))
        self.assertEqual(result["status"], "prefix_only")
        self.assertTrue(result["first_action"])
        self.assertIsNone(result["repaired_text"])
        self.assertEqual(result["search"]["status"], "blocked")

    def test_no_tyre_or_no_fit(self):
        truck = guide.plan_tyre(*inputs(self.truck))
        self.assertEqual((truck["status"], truck["keep"]), ("not_applicable", 6))
        self.assertIsNone(truck["selected"])
        other = bn.parse_sample(self.models["n00-12203-0"]).tree
        none = guide.plan_tyre(*inputs(other))
        self.assertEqual(none["status"], "no_fit")
        self.assertFalse(any(o["clear"] for o in none["options"]))
        self.assertIsNone(none["first_action"])

    def test_budget_exhaustion_is_not_a_proof_of_failure(self):
        result = guide.plan_tyre(*self.kart_input, budget=0)
        self.assertEqual(result["search"]["status"], "unknown")
        self.assertEqual(result["status"], "prefix_only")
        self.assertIsNone(result["repaired_text"])

    def test_respect_actual_static_tolerance(self):
        text, ldr, _ = self.kart_input
        with TemporaryDirectory() as folder:
            config = Path(folder)/"threshold.yaml"
            config.write_text("static_tolerance_ldu: 0.5\n", encoding="utf-8")
            strict = verify(ldr, required_wheels=4, config=config)
            d = guide.plan_tyre(text, ldr, strict)
        self.assertEqual((d["tolerance_ldu"], d["keep"], d["status"]), (.5, 12, "no_fit"))
        self.assertIsNone(d["selected"])
        self.assertIsNone(d["guided_prefix"])

    def test_reject_stale_or_incomplete_evidence(self):
        text, ldr, original = self.kart_input
        old = deepcopy(original)
        old["checks"]["static_collision"]["collisions"].pop()
        with self.assertRaises(ValueError):
            guide.plan_tyre(text, ldr, old)
        wrong_pose = inputs(probes.stud_move(self.kart, 5, (0, 3, 90)))[1]
        with self.assertRaises(ValueError):
            guide.plan_tyre(text, wrong_pose, original)
        missing = deepcopy(original)
        missing["checks"]["static_collision"]["missing_meshes"] = [9]
        self.assertEqual(guide.plan_tyre(text, ldr, missing)["status"], "unknown")
        missing = deepcopy(original)
        missing["connections"] = []
        self.assertEqual(guide.plan_tyre(text, ldr, missing)["status"], "unknown")
        wrong = deepcopy(original)
        wrong["config"]["motion_tolerance_ldu"] *= 2
        with self.assertRaises(ValueError):
            guide.plan_tyre(text, ldr, wrong)

    def test_auto_choice_is_identical_to_previous_manual_treatment(self):
        from decision.repairability_sampling import arms
        old = next(a for a in arms() if a["name"] == "K12-fixed")
        auto = guide.plan_tyre(*self.kart_input)
        self.assertEqual(old["base"].split("\n", 1)[1]+old["forced"], auto["guided_prefix"])
        self.assertEqual(RepairStudy(self.kart_input[0]).solve(12, tolerance=1.).witness.text, auto["repaired_text"])

    def test_cli_replays_generated_report_and_protects_previous_outputs(self):
        path = Path(__file__).parent/"models"/"n10-12101-0.path"
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            default = root/"first"
            guide.main([str(path), "--tolerance", "1", "--output", str(default)])
            result = json.loads((default/"decision.json").read_text(encoding="utf-8"))
            self.assertEqual(result["selected"], "50951")
            pre = (default/"guided.path").read_text(encoding="utf-8")
            self.assertEqual(len(bn.parse_sample(pre).tree.parts), 13)
            fixed = (default/"repaired.path").read_text(encoding="utf-8")
            self.assertTrue(fixed.startswith(pre))
            actual = guide._verify((default/"repaired.ldr").read_text(encoding="utf-8"), 1.)
            self.assertEqual(actual["checks"]["static_collision"]["status"], "PASS")
            self.assertEqual(actual["status"], "UNKNOWN")
            guide.main([str(path), "--report", str(default/"before.json"), "--output", str(root/"repeat")])
            self.assertEqual(fixed, (root/"repeat"/"repaired.path").read_text(encoding="utf-8"))
            guide.main([str(path), "--output", str(root/"tight")])
            self.assertEqual(verify((default/"repaired.ldr").read_text(encoding="utf-8"), required_wheels=4)
                             ["checks"]["static_collision"]["status"], "FAIL")
            self.assertFalse((root/"tight"/"guided.path").exists())
            with self.assertRaises(FileExistsError):
                guide.main([str(path), "--tolerance", "0.5", "--output", str(default)])
            self.assertEqual(fixed, (default/"repaired.path").read_text(encoding="utf-8"))
