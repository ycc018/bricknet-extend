import unittest
from pathlib import Path
from unittest.mock import patch
from dataclasses import asdict

from decision.experience import scope_of


class ScopeTests(unittest.TestCase):
    def test_first_regenerated_part(self):
        text = Path("tests/models/t0.8_10.path").read_text(encoding="utf-8")
        model = {"sequence": text}
        self.assertEqual("tyre", scope_of(model, 16))
        self.assertEqual("rim", scope_of(model, 15))
        self.assertEqual("mount", scope_of(model, 14))
        self.assertIsNone(scope_of(model, 999))


class ColdStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from candidate_pool.ledger import Pool
        from decision.repairability import RepairStudy
        from verifier import verify

        seq = Path("tests/models/t0.8_10.path").read_text(encoding="utf-8")
        car = RepairStudy(seq)
        pool = Pool("test", "A tiny car")
        cid, version = pool.register("car", car.ldr, car.text)
        pool.record_local(cid, version, verify(car.ldr, required_wheels=4))
        cls.model = pool.current(cid)

    def plan(self, history=(), budget=640, **opts):
        from decision.generation import plan
        from generators.bricknet import BrickNetSampler
        sampler = BrickNetSampler()
        # A fake counter makes archived probabilities testable without weights.
        with patch.object(BrickNetSampler, "reference_compatible", return_value=True), \
             patch.object(BrickNetSampler, "token_count", side_effect=lambda text: {
                 49: 602, 31: 360, 29: 330, 27: 300}.get(len(text.splitlines()), 100)):
            return plan(self.model, "A tiny car", sampler.identity, list(history), budget,
                        sampler=sampler, **opts)

    def test_measured_cross_vehicle_rate_and_current_cost(self):
        plan = self.plan()
        self.assertEqual((plan["keep"], plan["reason"]), (16, "grouped_probe"))
        rows = {r["keep"]: r for r in plan["estimates"]}
        best = rows[16]
        self.assertEqual((best["hits"], best["attempts"], best["cars"]), (2, 36, 2))
        self.assertEqual((best["cost"], best["retained_tokens"]), (243, 360))
        self.assertAlmostEqual(best["per_1000"], 1000*(2/36)/243)
        self.assertEqual(rows[15]["cars"], 1)
        self.assertIsNone(rows[15]["per_1000"])
        self.assertEqual(rows[15]["support"], "LOW_SUPPORT")

    def test_budget_and_direct_evidence_take_precedence(self):
        from decision.gain import Batch
        self.assertIsNone(self.plan(budget=639)["keep"])
        plan = self.plan()
        history = [asdict(Batch(plan["context"], 640, 14, seed, 1, 1, 540)) for seed in (1, 2)]
        self.assertEqual(self.plan(history)["reason"], "ranked")
        history = [asdict(Batch(plan["context"], 640, 16, 1, 1, 0, 450))]
        self.assertNotEqual(self.plan(history)["keep"], 16)

    def test_an_unrelated_task_does_not_borrow_successes(self):
        from decision.experience import observed, archive
        data = archive()
        group = ["static_collision", "sweep"]
        aggregate = observed(data, group, "tyre", "new")
        self.assertEqual(aggregate["attempts"], 36)
        row = next(r for r in data["observations"] if r["scope"] == "tyre")
        self.assertEqual(observed(data, group, "tyre", row["source"])["cars"], 1)
        self.assertIsNone(observed(data, ["mount"], "tyre", "x")["probability"])

    def test_unavailable_weights_do_not_trigger_archive(self):
        import tempfile
        from generators.bricknet import BrickNetSampler
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(BrickNetSampler(tmp).reference_compatible())

    def test_summary_labels_proxy_and_unknown(self):
        from pipeline.summary import _estimates
        lines = []
        _estimates(lines, {"seed": 25, "plan": self.plan()})
        md = "\n".join(lines)
        for text in ("阶段一", "2/36", "243", "样本不足", "轮架"):
            self.assertIn(text, md)
