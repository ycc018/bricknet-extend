"""限定装配编辑的下限、预算语义与实际复验。"""
from itertools import combinations
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import bricknet as bn
from decision import mechanical_probes as probes
from verifier import verify
from verifier.topology import parse_model

from decision import repairability as rp

MODELS = Path(__file__).parent / "models"
TRUCK = (MODELS / "n09-12203-0.path").read_text(encoding="utf-8")
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")


class CoverageTests(unittest.TestCase):
    def test_minimum_cover(self):
        self.assertEqual(rp.minimum_cover([]), 0)
        self.assertIsNone(rp.minimum_cover([{1, 2}, set()]))
        self.assertEqual(rp.minimum_cover([{6}, {9}, {6, 12}, {9, 12}]), 2)
        self.assertEqual(rp.minimum_cover([{5, 10, 7, 14}, {5, 10, 9, 12}]), 1)
        self.assertEqual(rp.minimum_cover([{1, 2}, {2, 3}, {1, 3}]), 2)

    def test_small_covers_match_exhaustive_subsets(self):
        rng = random.Random(5043)
        universe = list(range(7))
        for _ in range(100):
            groups = [set(rng.sample(universe, rng.randrange(5))) for _ in range(rng.randrange(10))]
            expected = next((i for i in range(8) for s in combinations(universe, i)
                             if all(g.intersection(s) for g in groups)), None)
            self.assertEqual(rp.minimum_cover(groups), expected)


class RepairabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truck = rp.RepairStudy(TRUCK)
        cls.kart = rp.RepairStudy(KART)

    def test_invalid_requests_and_missing_info(self):
        for x in (0, 16, -2, True, 2.0):
            with self.assertRaises(ValueError):
                self.kart.solve(x)
        with self.assertRaises(ValueError):
            rp.RepairStudy(KART+"bad\n")
        with self.assertRaises(ValueError):
            self.kart.solve(10, budget=-1)
        with self.assertRaises(ValueError):
            self.kart.solve(7, delete=(5,))
        with self.assertRaises(ValueError):
            self.kart.solve(7, delete=(7,))  # 四轮任务不能删轮胎
        with self.assertRaises(ValueError):
            self.kart.solve(12, max_edits=True)
        with self.assertRaises(ValueError):
            self.kart.solve(12, tolerance=-0.1)

    def test_budget_is_not_negative_evidence(self):
        r = self.kart.solve(10, budget=0)
        self.assertEqual((r.status, r.lower_bound, r.minimum, r.trials), ("unknown", 1, None, 0))
        self.assertIsNone(r.feasible)
        self.assertIsNone(r.witness)
        r = self.kart.solve(12, max_edits=1, budget=0)
        self.assertEqual((r.status, r.lower_bound, r.trials), ("over_limit", 2, 0))
        self.assertFalse(r.feasible)
        r = self.kart.solve(13)
        self.assertEqual(r.status, "blocked")
        self.assertIn((9, 12), r.uncovered)

    def test_exports_cannot_mix_new_failure_with_previous_model(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            yes = self.kart.solve(12, tolerance=1.)
            no = self.kart.solve(12, max_edits=1)
            rp.export(folder, "cart", yes, {"keep": 12})
            rp.export(folder, "cart", yes, {"keep": 12})
            with self.assertRaises(FileExistsError):
                rp.export(folder, "cart", no, {"keep": 12})
            self.assertEqual((folder/"cart.path").read_text(encoding="utf-8"), yes.witness.text)
            self.assertIn('"keep": 12', (folder/"cart.json").read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                rp.export(folder, "../cart", yes)
            (folder/"stale.ldr").write_text("older file", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                rp.export(folder, "stale", no)
            self.assertFalse((folder/"stale.json").exists())

    def test_actions_change_the_answer(self):
        r = self.truck.solve(6, delete=(6, 9))
        self.assertEqual((r.lower_bound, r.minimum), (2, 2))
        self.assertEqual([e.kind for e in r.witness.actions], ["delete", "delete"])
        self.assertEqual(r.witness.touched, (6, 9))
        self.assertEqual(r.witness.mechanism, "UNKNOWN")
        self.assertEqual(r.witness.prefix, 6)
        self.assertTrue(r.feasible)
        fixed = self.truck.solve(6)
        self.assertEqual((fixed.status, fixed.lower_bound, fixed.minimum), ("over_limit", 2, None))
        self.assertEqual(self.truck.solve(6, moves=False, tyres=False).status, "blocked")

    def test_cart_edit_distance_and_unsuccessful_lower_bound(self):
        last = self.kart.solve(12, tolerance=1.)
        self.assertEqual((last.lower_bound, last.minimum, last.witness.prefix), (2, 2, 12))
        self.assertEqual([(e.step, e.new) for e in last.witness.actions], [(12, "50951"), (14, "50951")])
        self.assertAlmostEqual(last.witness.max_depth, .918, delta=.005)
        later = self.kart.solve(10, tolerance=1.)
        self.assertEqual((later.lower_bound, later.minimum), (1, 2))
        earlier = self.kart.solve(5)
        self.assertEqual((earlier.lower_bound, earlier.minimum), (1, 1))
        self.assertEqual(earlier.witness.touched, (5, 6, 7, 8, 9))
        self.assertEqual(earlier.witness.support_change, ((5, 4, 2),))
        self.assertEqual(self.kart.solve(10, max_edits=1).status, "over_limit")
        self.assertEqual(self.kart.solve(12, tyres=False).status, "blocked")

    def test_added_constraints(self):
        self.assertEqual(self.kart.solve(5, min_studs=True, max_edits=1).status, "over_limit")
        self.assertEqual(self.kart.solve(12, tolerance=.5).status, "over_limit")
        strict = self.kart.solve(7, max_edits=4, moves=False, tolerance=.5)
        self.assertEqual((strict.status, strict.minimum), ("found", 4))
        self.assertTrue(all(e.new == "50951" for e in strict.witness.actions))
        self.assertFalse(self.kart.solve(12, max_edits=4, moves=False, tolerance=.5).feasible)

    def test_support_prefilter_matches_observed_contact_counts(self):
        s = self.kart
        base = s.original(1.)
        counts = {p["part"]: p["stud_links"] for p in base["supports"]}
        for edit, passed in ((rp.Edit(5, "stud", (0, 3, 90)), False),
                             (rp.Edit(12, "tyre", "50951"), True)):
            tree, alive = rp._apply(s.tree, [edit])
            g, _ = parse_model(bn.graph_to_ldr(bn.tree_to_graph(tree)))
            self.assertEqual(rp.support_possible(g, alive, counts), passed)
            measured = probes.analyze(bn.serialize_tree(tree), [])
            curr = {p["part"]: p["stud_links"] for p in measured["supports"]}
            self.assertEqual(all(curr[j] >= n for j, n in counts.items()), passed)
        with patch.object(s, "_report", side_effect=AssertionError("重复做旋转扫描")):
            r = s.solve(5, min_studs=True, allowed=(5,), max_edits=1)
            self.assertEqual(r.status, "over_limit")

    def test_clean_model_needs_no_edit(self):
        fixed = self.truck.solve(6, moves=False, delete=(6, 9))
        clean = rp.RepairStudy(fixed.witness.text).solve(6, max_edits=0)
        self.assertEqual((clean.lower_bound, clean.minimum, clean.status), (0, 0, "found"))
        self.assertEqual(clean.trials, 0)

    def test_second_edit_can_be_away_from_the_original_collisions(self):
        # #0 是根，不能随意移动它。仅开放底板 #1 和后写的支座 #10。
        # 开放 #1 的安装关系以后能把 #0 与 #10 的新冲突解开。
        hit = self.kart.solve(1, tyres=False, allowed=(1, 10))
        self.assertEqual((hit.minimum, hit.lower_bound), (2, 1))
        self.assertEqual({e.step for e in hit.witness.actions}, {1, 10})
        self.assertEqual(hit.witness.prefix, 1)

    def test_cached_collisions_match_verifier_after_moving_and_removing(self):
        for s, edits in ((self.truck, (rp.Edit(6, "delete", None),)),
                         (self.kart, (rp.Edit(10, "stud", (8, 3, 90)),)),
                         (self.kart, (rp.Edit(12, "tyre", "50951"),)),
                         (self.kart, (rp.Edit(1, "stud", (0, 4, 0)), rp.Edit(10, "stud", (10, 3, 90))))):
            tree, alive = rp._apply(s.tree, edits)
            g, _ = parse_model(bn.graph_to_ldr(bn.tree_to_graph(tree)))
            for tau in (1.0, .5):
                with TemporaryDirectory() as tmp:
                    config = Path(tmp) / "threshold.yaml"
                    config.write_text(f"static_tolerance_ldu: {tau}\n", encoding="utf-8")
                    checks = verify(bn.graph_to_ldr(g), required_wheels=4, config=config)["checks"]
                pairs = {tuple(h["parts"]) for h in checks["static_collision"]["collisions"]}
                pairs.update(tuple(t) for t in checks["duplicates"]["pairs"])
                self.assertEqual(s._conflicts(tree, alive, tau),
                                 tuple(sorted((alive[a], alive[b]) for a, b in pairs)))

    def test_valid_rim_fit_and_unrelated_overlap_use_different_limits(self):
        g = bn.parse_ldr((MODELS / "wheel-clip.ldr").read_text())
        s = rp.RepairStudy(bn.serialize_tree(bn.sample_tree(g, method="bfs", seed=0)))
        checked = verify(s.ldr)["checks"]["static_collision"]
        self.assertTrue(checked["fit_overlaps"])
        self.assertEqual(checked["status"], "PASS")
        self.assertEqual(s._conflicts(s.tree, range(s.n), .5), ())
        mixed = probes.retyre(self.kart.tree, {12: "50951", 14: "50951"})
        self.assertEqual(self.kart._conflicts(mixed, range(self.kart.n), .5), ((7, 14), (9, 12)))

    def test_missing_evidence_is_unknown(self):
        s = rp.RepairStudy(KART)
        with patch.object(s, "original", side_effect=FileNotFoundError):
            r = s.solve(10)
        self.assertIsNone(r.feasible)
        self.assertIsNone(r.minimum)

    def test_depth_one_matches_exhaustive_placements(self):
        for s, target in ((self.truck, 6), (self.kart, 10), (self.kart, 5)):
            base = s.original(1.0)
            feasible = False
            for op in probes.stud_options(s.tree, target):
                new = probes.stud_move(s.tree, target, op)
                if probes.static(new)["pairs"]:
                    continue
                if probes.screen(base["checks"], probes.analyze(bn.serialize_tree(new), [])):
                    feasible = True
                    break
            self.assertEqual(s.solve(target, max_edits=1, allowed=(target,)).feasible, feasible)

    def test_small_two_step_search_matches_enumeration_without_pruning(self):
        from itertools import product
        s = self.kart
        options = [probes.tyre_options(s.tree, i) for i in (12, 14)]
        for tau in (1., .5):
            feasible = []
            for a, b in product(*options):
                t = probes.retyre(s.tree, {12: a, 14: b})
                report = s._report(bn.serialize_tree(t), tau)
                if probes.screen(s.original(tau)["checks"], report):
                    feasible.append(int(a != "51011")+int(b != "51011"))
            self.assertEqual(feasible, [2] if tau == 1. else [])
            result = s.solve(12, moves=False, tolerance=tau)
            self.assertEqual(result.minimum, min(feasible, default=None))
            self.assertEqual(result.feasible, bool(feasible))
