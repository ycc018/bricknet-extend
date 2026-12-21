import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from test_decision_contract import MODELS, complete


class CLI(unittest.TestCase):
    def setUp(self):
        from decision.__main__ import main
        from pipeline.files import load

        self.main, self.load = main, load
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.here = Path(self.folder.name)
        self.out = self.here / "输出目录"
        self.model = MODELS / "two-axles.ldr"

    def call(self, *args, ok=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.main(list(map(str, args)))
        self.assertEqual(code, 0 if ok else 2, (out.getvalue(), err.getvalue()))
        return out.getvalue()

    def read(self, name="decision.json"):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def test_run_ingest_recheck_deliver(self):
        self.call("run", self.model, "--out", self.out)
        r = self.read()
        (q,) = r["requests"]
        self.assertEqual(
            (self.out / q["model_path"]).read_text(encoding="utf-8"), self.model.read_text(encoding="utf-8")
        )
        self.assertEqual(self.read(f"requests/{q['request_id']}.json"), q)
        self.assertIn("直行", (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertFalse((self.out / "accepted").exists())
        a = self.here / "a.json"
        a.write_text(json.dumps(complete(q, stability="UNKNOWN")), encoding="utf-8")
        first = self.call("assess", self.out / "requests" / (q["request_id"] + ".json"), a)
        self.assertEqual(json.loads(first)["classification"]["outcome"], "INCOMPLETE")
        self.call("resume", self.out, "--reports", a)
        self.assertEqual(self.read()["reason"], "EVIDENCE_INCOMPLETE")
        log = (self.out / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"reports/{q['request_id']}.json", log)
        self.assertIn("优先补充重力稳定性", log)
        self.call("resume", self.out, "--recheck", "C01", "--evidence", "mass-v2")
        (q2,) = self.read()["requests"]
        self.assertEqual(q2["recheck"]["evidence"], "mass-v2")
        self.assertEqual(q2["recheck"]["previous_request_id"], q["request_id"])
        self.assertEqual(q2["recheck"]["pending"], ["stability"])
        self.assertNotIn("recheck", q)
        self.call("resume", self.out, "--reports", a)
        self.assertEqual(self.read()["requests"], [q2])
        b = self.here / "b.json"
        b.write_text(json.dumps(complete(q2)), encoding="utf-8")
        self.call("resume", self.out, "--reports", b)
        self.assertEqual(self.read()["status"], "DELIVERED")
        self.assertIn("reports/" + q2["request_id"], (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertIn("红色车身通过", (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(
            (self.out / "accepted" / "C01-v1.ldr").read_bytes(), (self.out / q["model_path"]).read_bytes()
        )
        self.assertEqual(len(self.load(self.out).pool.state["ignored"]), 1)

    def test_summary_on_failed_and_unknown_checks_keeps_report_and_reason(self):
        self.call("run", self.model, "--external-first", "--out", self.out)
        (q,) = self.read()["requests"]
        report = complete(q, rotation="FAIL", ground_contact="UNKNOWN")
        row = next(r for r in report["results"] if r["check"] == "rotation")
        row.update(code="AXIS_LOCKED", evidence=[{"part_ids": [1, 2]}])
        reply = self.here / "failed.json"
        reply.write_text(json.dumps(report), encoding="utf-8")
        self.call("resume", self.out, "--reports", reply)
        md = (self.out / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"reports/{q['request_id']}.json", md)
        self.assertIn("C2", md)
        self.assertIn("#1、#2", md)
        self.assertIn("四轮接地", md)
        self.assertNotIn("优先补充", md)
        self.assertFalse((self.out / "accepted").exists())

    def test_no_overwrite_wrong_model_and_malformed_response(self):
        self.call("run", self.model, "--out", self.out)
        (q,) = self.read()["requests"]
        original = (self.out / "state.json").read_bytes()
        self.call("run", self.model, "--out", self.out, ok=False)
        obj = complete(q)
        obj["results"].pop()
        a = self.here / "bad.json"
        a.write_text(json.dumps(obj), encoding="utf-8")
        self.call("resume", self.out, "--reports", a, ok=False)
        (self.out / q["model_path"]).write_text("1 tampered", encoding="utf-8")
        self.call("resume", self.out, ok=False)
        self.assertEqual(original, (self.out / "state.json").read_bytes())

    def test_receiving_an_external_report_never_requires_rebuilding_existing_views(self):
        from unittest.mock import patch

        from pipeline.files import save

        self.call("run", self.model, "--out", self.out, "--external-first")
        engine = self.load(self.out)
        engine.state["comparisons"] = ["compare-C01.html"]
        (self.out / "compare-C01.html").write_text("offline", encoding="utf-8")
        save(self.out, engine)
        report = self.here / "reply.json"
        report.write_text(json.dumps(complete(self.read()["requests"][0])), encoding="utf-8")
        with patch("pipeline.compare.emit", side_effect=FileNotFoundError("no meshes")) as emit:
            self.call("resume", self.out, "--reports", report)
            emit.assert_not_called()
        self.assertEqual(self.read()["status"], "DELIVERED")
        self.assertEqual(self.read()["comparisons"], ["compare-C01.html"])

    def test_jsonl_import_dedup_and_invalid_rows(self):
        text = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")
        p = self.here / "samples.jsonl"
        rows = [
            {"id": "a", "text": text, "no_eos": True},
            {"id": "b", "text": text},
            {"id": "c", "text": text},
            {"text": "truncated"},
            {"ldr": "../outside.ldr"},
            {"ldr": "missing.ldr"},
        ]
        p.write_text("\n".join(map(json.dumps, rows)) + "\n{", encoding="utf-8")
        self.call("run", p, "--out", self.out, "--trials", 0)
        result = self.read()
        self.assertEqual(len(result["invalid"]), 5)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(result["candidates"][0]["outcome"], "FAILED")
        e = self.load(self.out)
        self.assertEqual(len(e.pool.candidates["C01"]["sources"]), 2)
        self.assertTrue((self.out / "C01/v1/model.path").is_file())
        self.assertEqual(self.read("C01/v1/stage-one.json")["status"], "FAIL")

    def test_externally_verified_same_task_and_captions(self):
        p = self.here / "samples.jsonl"
        (self.here / "car.ldr").write_bytes(self.model.read_bytes())
        p.write_text(json.dumps({"ldr": "car.ldr", "caption": "red car"}), encoding="utf-8")
        self.call("run", p, "--out", self.out, "--external-first")
        self.assertEqual(self.read()["prompt"], "red car")
        self.assertFalse((self.out / "C01/v1/stage-one.json").exists())
        with p.open("a") as fp:
            fp.write("\n" + json.dumps({"ldr": "car.ldr", "caption": "truck"}))
        self.call("run", p, "--out", self.here / "second", ok=False)
        self.call("run", self.model, "--out", self.here / "none", "--rollbacks", 1, ok=False)

    def test_user_protected_indices_require_a_single_sequence(self):
        self.call("run", self.model, "--out", self.out, "--removable", "1", ok=False)
        self.call("run", MODELS / "n10-12101-0.path", "--out", self.here / "one", "--protected", "56", ok=False)
