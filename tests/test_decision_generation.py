import unittest
from dataclasses import asdict
from pathlib import Path

from candidate_pool.ledger import Pool
from decision.gain import Batch
from decision.repairability import RepairStudy
from verifier import verify

KART = (Path(__file__).parent / "models/n10-12101-0.path").read_text(encoding="utf-8")


class Generation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from decision import generation

        cls.gen = generation
        cls.s = RepairStudy(KART)
        pool = Pool("case", "A go-kart")
        cid, v = pool.register("kart", cls.s.ldr, cls.s.text)
        pool.record_local(cid, v, verify(cls.s.ldr, required_wheels=4))
        cls.model = pool.current(cid)

    def test_bound_and_history(self):
        plan = self.gen.plan(self.model, "A go-kart", "model", [], 640)
        self.assertEqual(plan["keep"], 12)
        self.assertEqual(plan["max_keep"], 12)
        self.assertEqual(plan["reason"], "need_data")
        self.assertNotIn(13, plan["keeps"])
        self.assertIn(11, plan["keeps"])
        self.assertTrue(plan["scopes"])
        self.assertTrue(KART.startswith(plan["prefix"]))
        hist = [
            asdict(Batch(plan["context"], 640, k, seed, 1, 1, 200 if k == 12 else 120))
            for k in (11, 12)
            for seed in (42, 43)
        ]
        best = self.gen.plan(self.model, "A go-kart", "model", hist, 640)
        self.assertEqual((best["keep"], best["reason"]), (11, "ranked"))
        self.assertAlmostEqual(best["ranking"][0]["per_1000"], 1000 / 120)
        self.assertEqual(self.gen.plan(self.model, "other", "model", hist, 640)["keep"], 12)
        self.assertIsNone(self.gen.plan(self.model, "A go-kart", "model", hist, 639)["keep"])
        self.assertIsNone(self.gen.plan(dict(self.model, sequence=None), "A", "model", [], 640)["keep"])

    def test_report_specific_rollback_does_not_target_an_unrelated_local_collision(self):
        from test_decision_contract import complete

        pool = Pool("lock", "A go-kart")
        cid, version = pool.register("kart", self.s.ldr, self.s.text)
        pool.record_local(cid, version, self.model["local"]["report"])
        q = pool.issue(cid)
        report = complete(q, rotation="FAIL")
        lock = next(r for r in report["results"] if r["check"] == "rotation")
        lock.update(code="AXIS_LOCKED", evidence=[{"part_ids": [1, 5, 6]}])
        self.assertTrue(pool.receive(report))
        target = pool.current(cid)
        plan = self.gen.plan(target, "A go-kart", "model", [], 640)
        self.assertGreater(plan["keep"], 0)
        self.assertLessEqual(plan["keep"], 6)
        self.assertNotIn(12, plan["keeps"])
        self.assertFalse(any(s["reason"] == "TYRE_CONTACT" for s in plan["scopes"]))
        for finding in target["findings"]:
            finding["parts"] = []
        missing = self.gen.plan(target, "A go-kart", "model", [], 640)
        self.assertIsNone(missing["keep"])

    def test_equivalent_external_goals_share_history_only_when_evidence_matches(self):
        from test_decision_contract import complete

        def key(task, positions):
            pool = Pool(task, "A go-kart")
            cid, version = pool.register("kart", self.s.ldr, self.s.text)
            pool.record_local(cid, version, self.model["local"]["report"])
            q = pool.issue(cid)
            report = complete(q, static_collision="FAIL")
            row = next(r for r in report["results"] if r["check"] == "static_collision")
            row.update(code="STATIC_COLLISION", evidence=[{"part_ids": positions}])
            pool.receive(report)
            return self.gen.plan(pool.current(cid), "A go-kart", "model", [], 640)["context"]

        self.assertEqual(key("old", [9, 12]), key("new", [9, 12]))
        self.assertNotEqual(key("old", [9, 12]), key("old", [7, 14]))

    def test_rollback_needs_real_prefix_and_normal_end(self):
        p = self.gen.plan(self.model, "A go-kart", "model", [], 640)
        remainder = self.s.text[len(p["prefix"]) :]
        raw = {"continuation": remainder, "truncated": False, "tokens": 130}
        result = self.gen.decode(raw, self.s.text, p["keep"])
        self.assertEqual(result["ldr"], self.s.ldr)
        self.assertEqual(result["text"], self.s.text)
        self.assertEqual(self.gen.decode(dict(raw, truncated=True, tokens=640))["error"], "NO_EOS")
        self.assertIn("error", self.gen.decode(dict(raw, continuation="unparsable")))
        with self.assertRaises(ValueError):
            self.gen.decode(dict(raw, tokens=641))

    def test_equivalent_native_context_ignores_task_specific_view_filenames(self):
        from test_decision_contract import complete

        def key(task, score):
            pool = Pool(task, "A go-kart", preferences={"appearance": {}})
            cid, v = pool.register("kart", self.s.ldr, self.s.text)
            pool.record_local(cid, v, self.model["local"]["report"])
            q = pool.issue(cid)
            report = dict(complete(q, static_collision="FAIL"), unsupported=[])
            for item in report["results"]:
                if item["check"] == "static_collision":
                    item.update(code="STATIC_COLLISION", evidence=[{"part_ids": [9, 12]}])
                if item["check"] == "appearance":
                    item["evidence"] = [{"image": q["request_id"] + ".views/xp_zp.png", "score": score}]
            pool.receive(report)
            return self.gen.plan(pool.current(cid), "A go-kart", "plugin", [], 640)["context"]

        self.assertEqual(key("one", 0.2), key("two", 0.2))
        self.assertNotEqual(key("one", 0.2), key("two", 0.3))

    def test_progress_checked_from_same_scope(self):
        from decision.mechanical_probes import _decode, retyre

        new = retyre(self.s.tree, {12: "50951", 14: "50951"})
        report = verify(_decode(new)[1], required_wheels=4)
        self.assertFalse(self.gen.progress(self.model, report))
        fixed = retyre(self.s.tree, {i: "50951" for i in (7, 9, 12, 14)})
        self.assertTrue(self.gen.progress(self.model, verify(_decode(fixed)[1], required_wheels=4)))
        self.assertFalse(self.gen.progress(self.model, self.model["local"]["report"]))
        self.assertFalse(self.gen.progress(self.model, None))

    def test_explicit_weights_lazy(self):
        inp = self.gen.BrickNetSampler("does-not-exist")
        with self.assertRaisesRegex(FileNotFoundError, "Qwen3"):
            inp("A car", "", 900)
