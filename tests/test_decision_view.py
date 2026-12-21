import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_decision_contract import MODELS

from decision.repairability import RepairStudy
from pipeline.controller import Engine, Limits


class Comparison(unittest.TestCase):
    def test_only_generated_variants_and_safe_links_are_included(self):
        from pipeline.compare import build, emit

        s = RepairStudy((MODELS / "n09-12203-0.path").read_text(encoding="utf-8"))
        engine = Engine("comparison", "</script><b>unsafe</b>", limits=Limits(removable=(6, 9), trials=60))
        engine.add("truck", s.ldr, s.text)
        result = engine.run()
        data = build(engine, result["searches"][0])
        self.assertEqual(len(data["models"]), 2)
        a, b = data["models"]
        self.assertEqual(b["role"], "preferred")
        self.assertEqual(len(a["parts"]) - len(b["parts"]), 2)
        self.assertEqual(b["path"], "C01/v2/model.ldr")
        self.assertEqual(len(a["faults"]), 4)
        self.assertEqual(b["faults"], [])
        self.assertTrue(all(p["number"] not in (6, 9) for p in b["parts"]))
        self.assertTrue(data["meshes"])
        with TemporaryDirectory() as tmp:
            page = emit(engine, Path(tmp))[0]
            html = page.read_text(encoding="utf-8")
            self.assertIn("C01/v2/model.ldr", html)
            self.assertNotIn("</script><b>", html)
            self.assertNotIn("__RESULTS__", html)
            self.assertNotIn("https://", html)
