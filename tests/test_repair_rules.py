"""从实际阶段一报告验证诊断、权限和局部试装的边界。"""
from copy import deepcopy
from pathlib import Path
import unittest

import bricknet as bn
from decision import mechanical_probes as probes
from decision.repair_rules import diagnose
from decision.repair_review import review, read_preference
from decision.repair_rule_study import replay, compare, preference_bound
from verifier import verify


ROOT = Path(__file__).resolve().parents[1]


def fixture(name):
    return verify((ROOT / name).read_text(encoding="utf-8"))


def index(rows):
    return {row["rule"]: row for row in rows}


class RepairRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        truck, kart = probes.examples()
        cls.truck, cls.kart = map(bn.serialize_tree, (truck, kart))
        cls.kart_report = verify(probes._decode(kart)[1], required_wheels=4)

    def test_merge_evidence_by_unordered_pair_without_losing_sources(self):
        report = deepcopy(self.kart_report)
        d = diagnose(report)
        self.assertEqual(report, self.kart_report)
        self.assertEqual([f["parts"] for f in d["findings"]], [[7, 14], [9, 12]])
        for f in d["findings"]:
            self.assertEqual(f["code"], "STATIC_COLLISION")
            self.assertEqual(len(f["sources"]), 3)
            self.assertEqual(f["tyres"], f["parts"])
        self.assertEqual([x["status"] for x in d["pending"]], ["SKIPPED"] * 4)
        self.assertEqual({p["reason"] for p in d["pending"]}, {"INITIAL_INTERFERENCE"})
        self.assertEqual({s["reason"] for s in d["scopes"]}, {"TYRE_CONTACT", "RIM_TYRE_FIT"})

    def test_motion_is_not_a_static_collision_or_a_lock(self):
        d = diagnose(fixture("tests/models/arm-blocked.ldr"))
        f, = d["findings"]
        self.assertEqual((f["code"], f["parts"], f["first_blocked_deg"]),
                         ("ROTATION_BLOCKED", [0, 5], 98.0))
        self.assertEqual([s["parts"] for s in d["scopes"]], [[0], [5]])

    def test_locked_path_and_lost_support_are_distinct(self):
        d = diagnose(fixture("axis-review/round-cross.ldr"))
        self.assertEqual([f["code"] for f in d["findings"]], ["AXIS_LOCKED"])
        self.assertEqual(d["scopes"], [dict(level="MOUNT", reason="AXIS_LOCKED", parts=[2])])
        d = diagnose(fixture("tests/models/missing-bush.ldr"))
        f, = d["findings"]
        self.assertEqual((f["code"], f["direction"], f["loss_at_ldu"]),
                         ("SUPPORT_LOST", "negative", 37.5))
        self.assertFalse(d["scopes"])

    def test_unknown_skipped_and_pass_do_not_create_repairs(self):
        clip = diagnose(fixture("tests/models/wheel-clip.ldr"))
        self.assertEqual((clip["status"], clip["findings"]), ("UNKNOWN", []))
        self.assertIn("CLIP_RETENTION_UNVERIFIED", {p["reason"] for p in clip["pending"]})
        self.assertFalse(diagnose(verify("unsupported"))["findings"])
        bad = diagnose(verify(""))
        self.assertEqual(bad["findings"][0]["code"], "EMPTY_MODEL")
        good = diagnose(fixture("tests/models/two-axles.ldr"))
        self.assertEqual((good["status"], good["findings"], good["pending"]), ("PASS", [], []))

    def test_do_not_invent_static_failure_from_motion_only(self):
        r = deepcopy(self.kart_report)
        r["checks"]["static_collision"].update(status="PASS", collisions=[])
        r["config"]["static_tolerance_ldu"] = 3
        d = diagnose(r)
        self.assertEqual([f["code"] for f in d["findings"]], ["INITIAL_INTERFERENCE"] * 2)

    def test_broken_inputs_do_not_silently_create_proposals(self):
        for ids in ([-1, 7], [True, 7], [7, 7], [7, 99]):
            r = deepcopy(self.kart_report)
            r["checks"]["static_collision"]["collisions"][0]["parts"] = ids
            with self.assertRaises(ValueError):
                diagnose(r)
        r = deepcopy(self.kart_report)
        r["status"] = "PASS"
        with self.assertRaises(ValueError):
            diagnose(r)

    def test_kart_several_probes_and_two_different_costs(self):
        result = review(self.kart, budget=100)
        runs = index(result["probes"])
        self.assertEqual(set(runs), {"REPLACE_TYRE", "MOVE_SUPPORT"})
        tyre, mount = runs["REPLACE_TYRE"], runs["MOVE_SUPPORT"]
        self.assertEqual((tyre["keep"], tyre["allowed"]), (12, [12, 14]))
        self.assertEqual([a["new"] for a in tyre["search"]["witness"]["actions"]], ["50951"]*2)
        self.assertEqual(mount["search"]["witness"]["touched"], (5, 6, 7, 8, 9))
        self.assertEqual(mount["search"]["witness"]["support_change"], ((5, 4, 2),))
        for run in runs.values():
            self.assertEqual(run["after"]["status"], "UNKNOWN")
            self.assertEqual(run["after"]["findings"], [])
            self.assertIn("UNSUPPORTED_RETENTION", {p["reason"] for p in run["after"]["pending"]})
        self.assertEqual(result["before"]["status"], "FAIL")

    def test_truck_guards_only_removable_with_explicit_permission(self):
        normal = review(self.truck, budget=100)
        self.assertEqual(len(normal["before"]["findings"]), 4)
        move, = normal["probes"]
        self.assertEqual((move["rule"], move["allowed"]), ("MOVE_GUARD", [6, 9]))
        self.assertEqual(move["search"]["status"], "over_limit")
        self.assertEqual(normal["next"], "EXPAND_SCOPE")
        optional = review(self.truck, removable=(6, 9), budget=100)
        drop = index(optional["probes"])["REMOVE_GUARD"]
        self.assertEqual(drop["after"]["status"], "UNKNOWN")
        self.assertEqual(drop["search"]["witness"]["touched"], (6, 9))
        with self.assertRaises(ValueError):
            review(self.truck, removable=(1,))
        with self.assertRaises(ValueError):
            review(self.truck, removable=(6,), protected=(6,))

    def test_limits_are_not_negative_evidence_and_frozen_descendants_stay_put(self):
        pending = review(self.kart, budget=0)
        self.assertEqual(pending["next"], "BUDGET_LIMIT")
        self.assertTrue(all(p["search"]["status"] == "unknown" for p in pending["probes"]))
        blocked = review(self.kart, protected=(7, 12), budget=0)
        self.assertFalse(blocked["probes"])
        self.assertEqual(blocked["next"], "EXPAND_SCOPE")
        held = review(self.kart, replace_tyres=False, budget=0)
        self.assertEqual([p["rule"] for p in held["probes"]], ["MOVE_SUPPORT"])

    def test_model_is_restricted_to_existing_ideas(self):
        r = review(self.kart, replace_tyres=False)
        self.assertEqual(r["next"], "PROBES_READY")
        self.assertEqual(read_preference(r, {"prefer": "MOVE_SUPPORT"}), "MOVE_SUPPORT")
        for message in ({"prefer": "REPLACE_TYRE"}, {"prefer": "MOVE_SUPPORT", "accept": True},
                        {"prefer": "REMOVE_GUARD"}, {"prefer": "MOVE_SUPPORT", "parts": [5]},
                        None, {}, {"prefer": "ACCEPT"}):
            self.assertIsNone(read_preference(r, message))
        exhausted = review(self.kart, budget=0)
        self.assertIsNone(read_preference(exhausted, {"prefer": "MOVE_SUPPORT"}))

    def test_study_debits_one_shared_budget_and_stops_at_first_witness(self):
        miss = dict(status="over_limit", trials=7)
        win = dict(status="found", trials=4)
        self.assertEqual(replay([miss, win], 10), (False, 10))
        self.assertEqual(replay([miss, win], 11), (True, 11))
        self.assertEqual(replay([win, miss], 11), (True, 4))
        self.assertEqual(replay([miss], 20), (False, 7))
        with self.assertRaises(ValueError):
            replay([dict(status="unknown", trials=2), win], 10)
        rows = [dict(case="a", probes=[dict(search=miss)], next="EXPAND_SCOPE"),
                dict(case="b", probes=[], next="DIAGNOSIS_ONLY")]
        broad = [dict(case="a", search=win)]
        result = compare(rows, broad, (10, 11))
        self.assertEqual([item["hits"] for item in result], [0, 1, 0, 0, 1, 1])
        with self.assertRaises(ValueError):
            compare(rows, [], (10,))

    def test_oracle_can_only_move_an_existing_safe_probe_to_the_front(self):
        miss = dict(status="over_limit", trials=6)
        win = dict(status="found", trials=40)
        probes = [dict(edit="tyre", search=miss), dict(edit="stud", search=win)]
        rows = [dict(case="a", next="COMPARE_WITNESSES", probes=probes)]
        broad = [dict(case="a", search=dict(status="found", trials=1))]
        a, b, c = preference_bound(rows, broad, (10, 40, 100))
        self.assertEqual((a["fixed"], a["best"]), (0, 0))
        self.assertEqual((b["fixed"], b["best"], b["extra"]), (0, 1, ["a"]))
        self.assertEqual((c["fixed"], c["best"], c["saved_on_common"]), (1, 1, 6))
        rows[0]["probes"][1]["edit"] = "delete"
        self.assertEqual(preference_bound(rows, broad, (40,))[0]["best"], 0)

    def test_broken_pair_status_and_missing_mesh_must_not_be_silently_ignored(self):
        r = deepcopy(self.kart_report)
        r["checks"]["static_collision"].update(missing_meshes=[0])
        self.assertIn("MISSING_MESH", {p["reason"] for p in diagnose(r)["pending"]})
        r["checks"]["static_collision"]["collisions"] = []
        with self.assertRaises(ValueError):
            diagnose(r)

    def test_no_deletion_in_semantic_response_even_with_permission(self):
        d = review(self.truck, removable=(6, 9))
        self.assertIn("REMOVE_GUARD", index(d["probes"]))
        self.assertIsNone(read_preference(d, {"prefer": "REMOVE_GUARD"}))

    def test_malformed_joints_cannot_cancel_other_failures(self):
        r = deepcopy(self.kart_report)
        r["joints"][0]["status"] = "PASS"
        with self.assertRaises(ValueError):
            diagnose(r)
        r = deepcopy(self.kart_report)
        r["checks"]["mechanism"]["status"] = "PASS"
        with self.assertRaises(ValueError):
            diagnose(r)

    def test_consistency_for_non_target_and_invalid_motion_evidence(self):
        report = deepcopy(self.kart_report)
        report["joints"][0]["rotation"]["first_blocked_deg"] = 22
        with self.assertRaises(ValueError):
            diagnose(report)
        report = deepcopy(self.kart_report)
        report["joints"][0]["target"] = False
        result = diagnose(report)
        self.assertEqual(sum(len(f["sources"]) for f in result["findings"]), 5)
        self.assertEqual(len(result["pending"]), 3)

    def test_preserve_unknown_retention_even_with_a_known_fit_problem(self):
        p = (ROOT / "tests/models/wheel-clip.ldr").read_text()
        report = verify(p.replace("30 21", "32 21"), required_wheels=1)
        d = diagnose(report)
        self.assertEqual([f["code"] for f in d["findings"]], ["CLIP_NOT_SEATED"])
        self.assertEqual([s["reason"] for s in d["scopes"]], ["CLIP_NOT_SEATED"])
        self.assertEqual(d["status"], "FAIL")

    def test_multiple_reports_of_the_same_duplicate(self):
        text = (ROOT / "tests/models/two-axles.ldr").read_text()
        row = next(l for l in text.splitlines() if l.startswith("1 "))
        d = diagnose(verify(text.rstrip()+"\n"+row+"\n"))
        copies = [f for f in d["findings"] if f["code"] == "DUPLICATE"]
        self.assertEqual(len(copies), 1)
        self.assertGreaterEqual(len(copies[0]["sources"]), 2)
        self.assertNotIn(copies[0]["parts"], [f["parts"] for f in d["findings"]
                                              if f["code"] == "STATIC_COLLISION"])
