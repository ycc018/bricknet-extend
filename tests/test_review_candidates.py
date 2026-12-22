"""Review-only previews must never relax mechanical acceptance."""

import io
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_display import BLUE, GOOD, Capture, report

from decision.contract import read
from pipeline.cli import main
from pipeline.controller import Engine, Limits
from pipeline.display import link_comparisons, present
from pipeline.files import load, save
from pipeline.runtime import drive


def clip_report(q, score=0.81, **states):
    r = report(q, retention="UNKNOWN", **states)
    items = {item["check"]: item for item in r["results"]}
    items["wheel_count"]["evidence"] = [{"part_ids": [0, 1, 2, 3], "observed": 4}]
    code = "CLIP_RETENTION_UNVERIFIED"
    items["retention"].update(
        code=code,
        evidence=[
            dict(status="UNKNOWN", code=code, module="wheel_clip", wheel_ids=[i], target_id=f"axis_{i}")
            for i in range(4)
        ],
    )
    items["appearance"]["evidence"] = [{"score": score}]
    return r


class ReviewCandidates(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.render = Capture(self.folder)

    def batch(self, *parts, **limits):
        engine = Engine(
            "review",
            "A car",
            preferences={"appearance": {"min_score": 0.5}},
            limits=Limits(external_first=True, trials=0, **limits),
        )
        for ldr in parts:
            engine.add("model", ldr)
        return engine, engine.run()["requests"]

    def test_ranks_only_the_current_clip_cases_and_previews_one(self):
        e, (q1, q2, q3) = self.batch(GOOD, BLUE, BLUE.replace("1 1 ", "1 2 "))
        e.receive(clip_report(q1, 0.97, static_collision="FAIL"))
        e.receive(clip_report(q2, 0.19, appearance="FAIL"))
        e.receive(clip_report(q3, 0.88))
        result = drive(e, self.folder, renderer=self.render)
        self.assertEqual(result["status"], "STOPPED")
        self.assertEqual(result["reason"], "EVIDENCE_INCOMPLETE")
        self.assertEqual(result["accepted"], [])
        self.assertEqual([x["candidate_id"] for x in result["review_candidates"]], ["C03", "C02"])
        self.assertTrue(all(x["outcome"] == "INCOMPLETE" for x in result["review_candidates"]))
        self.assertFalse((self.folder / "accepted").exists())
        self.assertFalse((self.folder / "display.json").exists())
        item = result["review_preview"]
        self.assertEqual((item["candidate_id"], item["status"]), ("C03", "READY"))
        self.assertEqual(self.render.inputs, [(e.pool.current("C03")["ldr"], "standard")])
        self.assertEqual(read(self.folder / "reports/review-R0003.json"), clip_report(q3, 0.88))
        before = (self.folder / "state.json").read_bytes()
        again = present(self.folder, load(self.folder), renderer=self.render)
        self.assertEqual(again["review_preview"], item)
        self.assertEqual((self.folder / "state.json").read_bytes(), before)
        self.assertEqual(len(self.render.inputs), 1)
        self.assertEqual(link_comparisons(self.folder, e, [])["review_preview"], item)
        self.assertEqual(read(self.folder / "decision.json")["review_preview"], item)
        page = (self.folder / "README.md").read_text(encoding="utf-8")
        for text in (
            "待实物验证",
            "C03",
            "12/13",
            item["image_path"],
            "防脱",
            "0.880",
            "0.190",
            "改装已有任务",
        ):
            self.assertIn(text, page)

    def test_full_winner_preempts_review_and_never_inherits_its_score(self):
        e, (old, new) = self.batch(BLUE, GOOD)
        e.receive(clip_report(old, 0.99))
        e.receive(report(new, appearance="FAIL"))
        result = drive(e, self.folder, renderer=self.render)
        self.assertEqual([x["candidate_id"] for x in result["accepted"]], ["C02"])
        self.assertEqual(self.render.inputs, [(GOOD, "high")])
        self.assertNotIn("review_preview", result)
        self.assertNotIn("改装已有任务", (self.folder / "README.md").read_text(encoding="utf-8"))

    def test_eligible_count_is_separate_from_requested_selection(self):
        e, (q1, q2) = self.batch(BLUE, GOOD)
        e.receive(report(q1, appearance="FAIL"))
        e.receive(report(q2))
        result = drive(e, self.folder)
        self.assertEqual([x["candidate_id"] for x in result["accepted"]], ["C02"])
        page = (self.folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("通过必检 2 辆，入选 1 辆", page)

    def test_incomplete_details_and_other_faults_must_not_be_promoted(self):
        for issue in (
            "other",
            "skipped",
            "mixed",
            "missing",
            "wheel",
            "duplicate",
            "blank",
            "unknown",
            "failed",
        ):
            with self.subTest(issue=issue):
                e, (q,) = self.batch(GOOD)
                r = clip_report(q)
                rows = {x["check"]: x for x in r["results"]}
                retention = rows["retention"]
                if issue == "other":
                    retention["code"] = "PIN_RETENTION_UNVERIFIED"
                elif issue == "skipped":
                    rows["straight_roll"]["status"] = "SKIPPED"
                elif issue == "mixed":
                    retention["evidence"][-1]["code"] = "JOURNAL_RETENTION_UNVERIFIED"
                elif issue == "missing":
                    retention["evidence"].clear()
                elif issue == "wheel":
                    retention["evidence"][-1]["wheel_ids"] = [1]
                elif issue == "duplicate":
                    retention["evidence"][-1]["target_id"] = "axis_0"
                elif issue == "blank":
                    retention["evidence"][-1]["target_id"] = " "
                elif issue == "unknown":
                    rows["mount"]["status"] = "UNKNOWN"
                else:
                    rows["ground_contact"]["status"] = "FAIL"
                e.receive(r)
                self.assertFalse(drive(e, self.folder / issue, renderer=self.render)["review_candidates"])
        self.assertEqual(self.render.inputs, [])

    def test_recheck_and_new_version_invalidate_previous_preview(self):
        e, (q,) = self.batch(GOOD)
        e.receive(clip_report(q))
        first = drive(e, self.folder, renderer=self.render)["review_preview"]
        e.recheck("C01", "another measurement")
        (q2,) = e.run()["requests"]
        self.assertFalse(e.result()["review_candidates"])
        self.assertFalse(e.receive(clip_report(q)))
        e.receive(clip_report(q2))
        second = drive(e, self.folder, renderer=self.render)["review_preview"]
        self.assertNotEqual(first["image_path"], second["image_path"])
        self.assertEqual(second["request_id"], q2["request_id"])
        e.pool.revise("C01", 1, BLUE, None, "LOCAL_REPAIR")
        self.assertFalse(e.result()["review_candidates"])
        self.assertNotIn("review_preview", present(self.folder, e, renderer=self.render))
        self.assertEqual(len(self.render.inputs), 2)

    def test_disabled_render_is_optional_and_cli_can_refresh_without_sampling(self):
        e, (q,) = self.batch(GOOD)
        e.receive(clip_report(q))
        result = drive(e, self.folder)
        self.assertEqual(len(result["review_candidates"]), 1)
        self.assertNotIn("review_preview", result)
        self.assertFalse((self.folder / "previews").exists())
        before = (self.folder / "state.json").read_bytes()
        log = io.StringIO()
        with redirect_stdout(log):
            self.assertEqual(main(["review", str(self.folder)]), 0)
        self.assertIn("待实物验证 1", log.getvalue())
        self.assertEqual((self.folder / "state.json").read_bytes(), before)

    def test_failed_preview_keeps_original_decision_and_allows_retry(self):
        e, (q,) = self.batch(GOOD)
        e.receive(clip_report(q))
        self.render.mode = "missing"
        result = drive(e, self.folder, renderer=self.render)
        self.assertEqual(result["review_preview"]["status"], "FAILED")
        self.assertEqual(link_comparisons(self.folder, e, [])["review_preview"]["status"], "FAILED")
        self.render.mode = "ok"
        again = present(self.folder, e, renderer=self.render)
        self.assertEqual(again["review_preview"]["status"], "READY")
        self.assertEqual(again["accepted"], [])
        path = self.folder / again["review_preview"]["image_path"]
        path.write_bytes(b"bad")
        self.assertNotIn("review_preview", present(self.folder, e))

    def test_changed_report_does_not_receive_a_review_link(self):
        e, (q,) = self.batch(GOOD)
        e.receive(clip_report(q))
        e.run()
        save(self.folder, e)
        (self.folder / "reports/review-R0001.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            present(self.folder, e, renderer=self.render)
        self.assertFalse(self.render.inputs)

    def test_restore_derives_review_from_reports_even_with_stale_summary_keys(self):
        e, (q,) = self.batch(GOOD)
        e.receive(clip_report(q, static_collision="FAIL"))
        e.run()
        data = e.snapshot()
        data["engine"]["review_candidates"] = [{"candidate_id": "C01"}]
        data["engine"]["review_preview"] = {"image_path": "old.png"}
        current = Engine.restore(data).result()
        self.assertEqual(current["review_candidates"], [])
        self.assertNotIn("review_preview", current)
