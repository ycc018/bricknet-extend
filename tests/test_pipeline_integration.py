"""Use actual v0.1 reports and fixed variants. No language-model weights required."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from decision import contract
from pipeline.controller import Engine, Limits
from pipeline.files import load
from verifier.contract import verify_request

MODELS = Path(__file__).parent / "models"
GOOD = (MODELS / "two-axles-tyres.ldr").read_text(encoding="utf-8")
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")


class NativeContract(unittest.TestCase):
    def test_disconnected_components_match_in_memory_and_file_based_reports(self):
        import json

        with TemporaryDirectory() as temp:
            root = Path(temp)
            split = GOOD.rstrip() + "\n1 4 500 0 0 1 0 0 0 1 0 0 0 1 3022.dat\n"
            (root / "split.ldr").write_text(split, encoding="utf8")
            request = dict(self.q, model_path="split.ldr")
            path = root / "split.json"
            path.write_text(json.dumps(request), encoding="utf8")
            report = verify_request(path)
            row = next(c for c in report["results"] if c["check"] == "connectivity")
            self.assertEqual(row["code"], "DISCONNECTED")
            self.assertEqual(row["evidence"][0]["component_count"], 2)
            ids = [e["part_ids"] for e in row["evidence"][1:]]
            self.assertTrue(all(isinstance(group, list) for group in ids))
            self.assertIn([len([s for s in GOOD.splitlines() if s.startswith("1 ")])], ids)
            memory = contract.report_diagnosis(request, report)
            self.assertEqual(memory, contract.report_diagnosis(request, json.loads(json.dumps(report))))
            self.assertIn("connectivity", memory["classification"]["failed"])
            self.assertEqual(memory["classification"]["outcome"], "FAILED")

    @classmethod
    def setUpClass(cls):
        path = MODELS / "straight-roll.request.json"
        cls.q = contract.read(path)
        cls.r = verify_request(path)

    def test_real_positive_requires_all_thirteen(self):
        self.assertEqual(contract.assess(self.q, self.r)["outcome"], "ELIGIBLE")
        r = deepcopy(self.r)
        r["results"].pop()
        with self.assertRaises(ValueError):
            contract.assess(self.q, r)
        r["unsupported"].append("straight_roll")
        d = contract.report_diagnosis(self.q, r)
        self.assertEqual(d["classification"]["outcome"], "INCOMPLETE")
        self.assertEqual(d["classification"]["pending"], ["straight_roll"])
        self.assertEqual(d["uncertainties"][0]["code"], "UNSUPPORTED")
        self.assertNotIn("straight_roll", [x["check"] for x in r["results"]])

    def test_reject_partial_wrong_or_duplicate_requests_and_reports(self):
        for name in ("unknown", "parse", None, 123):
            with self.subTest(name=name), self.assertRaises(ValueError):
                contract.assess(self.q, dict(self.r, unsupported=[name]))
        for field, val in (
            ("request_id", "old"),
            ("version", True),
            ("schema_version", "0.2"),
            ("candidate_id", "other"),
            ("unsupported", {}),
        ):
            with self.assertRaises(ValueError):
                contract.assess(self.q, dict(self.r, **{field: val}))
        for field, val in (
            ("wheel_count", {"expected": 2}),
            ("sweep", {"range_deg": 90}),
            ("straight_roll", {"surface": "slope"}),
        ):
            q = deepcopy(self.q)
            q["required"][field] = val
            with self.assertRaises(ValueError):
                contract.assess(q, self.r)
        with self.assertRaises(ValueError):
            contract.assess(dict(self.q, required={"parse": {}}), self.r)

    def test_unresolved_preference_cannot_block_positive(self):
        q = dict(self.q, preferred={"appearance": {}})
        d = contract.report_diagnosis(q, dict(self.r, unsupported=["appearance"]))
        self.assertEqual(d["classification"]["outcome"], "ELIGIBLE")
        self.assertEqual(d["preferences"], {"appearance": "UNKNOWN"})


class LocalLoop(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "联调"
        self.folder.mkdir()

    def run_local(self, e):
        from pipeline.runtime import drive

        return drive(e, self.folder)

    def test_real_clip_wheels_become_a_separately_verified_pair_of_axles(self):
        from pipeline.refit import build
        from pipeline.runtime import drive

        # Two wheel holders under a 2x6 plate. No saved report or language model involved.
        assembly = ["1 4 0 0 0 0 0 -1 0 1 0 1 0 0 3795.dat"]
        for z in (-60, 60):
            assembly.append(f"1 0 0 0 {z} 1 0 0 0 1 0 0 0 1 6157.dat")
            for x in (-40, 40):
                sign = -1 if x > 0 else 1
                rim = f"0 0 {sign} 0.707107 -0.707107 0 {sign*0.707107} {sign*0.707107} 0"
                tyre = f"0 0 -1 {-sign*0.707107} -0.707107 0 -0.707107 {sign*0.707107} 0"
                assembly.append(f"1 0 {x} 5 {z} {rim} 93595.dat")
                assembly.append(f"1 0 {x} 5 {z} {tyre} 50951.dat")
        first = Engine("clip", "A car", preferences={}, limits=Limits(external_first=True, trials=0))
        first.add("minimal", "\n".join(assembly) + "\n")
        raw = self.run_local(first)
        self.assertEqual(raw["accepted"], [])
        self.assertEqual(raw["review_candidates"][0]["pending"], ["retention"])
        before = (self.folder / "state.json").read_bytes()
        refit = build(load(self.folder), "two_axles")
        out = self.folder.parent / "refit"
        result = drive(refit, out)
        self.assertEqual(result["status"], "DELIVERED")
        self.assertEqual((result["used"]["checks"], result["used"]["tokens"]), (1, 0))
        self.assertEqual(len(result["accepted"]), 1)
        report = load(out).pool.current("C01")["report"]
        self.assertNotEqual(report["request_id"], raw["review_candidates"][0]["request_id"])
        checks = {x["check"]: x for x in report["results"]}
        self.assertTrue(all(checks[k]["status"] == "PASS" for k in contract.REQUIRED))
        self.assertEqual(checks["straight_roll"]["evidence"][0]["assumed_retained_axes"], [])
        self.assertEqual(before, (self.folder / "state.json").read_bytes())

    def test_manual_refit_has_two_retained_axles_without_simulation_assumptions(self):
        path = MODELS.parents[1] / "experiments/c03-refit/C03-refit.ldr"
        e = Engine("refit", "A four-wheel car", preferences={}, limits=Limits(external_first=True))
        e.add(path.name, path.read_text(encoding="utf-8"))
        result = self.run_local(e)
        self.assertEqual((result["status"], result["used"]["checks"]), ("DELIVERED", 1))
        self.assertEqual(result["review_candidates"], [])
        (report_path,) = (self.folder / "reports").glob("*.json")
        checks = {x["check"]: x for x in contract.read(report_path)["results"]}
        self.assertEqual(set(checks), set(contract.REQUIRED))
        self.assertTrue(all(row["status"] == "PASS" for row in checks.values()))
        axles = checks["retention"]["evidence"]
        self.assertEqual([x["module"] for x in axles], ["shared_axle", "shared_axle"])
        self.assertEqual(len({wheel for axle in axles for wheel in axle["wheel_ids"]}), 4)
        for axle in axles:
            for side in ("negative", "positive"):
                self.assertEqual(axle[side]["status"], "PASS")
        self.assertEqual(checks["straight_roll"]["evidence"][0]["assumed_retained_axes"], [])

    def test_real_reports_and_replay(self):
        e = Engine("verify", "A four-wheel chassis", preferences={}, limits=Limits(external_first=True))
        e.add("chassis", GOOD)
        r = self.run_local(e)
        self.assertEqual((r["status"], r["used"]["checks"]), ("DELIVERED", 1))
        self.assertFalse(r["requests"])
        self.assertEqual((self.folder / "accepted/C01-v1.ldr").read_text(encoding="utf-8"), GOOD)
        (q,) = (self.folder / "requests").glob("*.json")
        self.assertEqual(contract.read(q)["schema_version"], "0.1")
        self.assertEqual(
            (q.parent / contract.read(q)["model_path"]).resolve(),
            (self.folder / "C01/v1/model.ldr").resolve(),
        )
        self.assertEqual(contract.read(self.folder / "reports" / q.name), verify_request(q))
        self.assertEqual(load(self.folder).result()["accepted"], r["accepted"])
        self.assertFalse(e.receive(verify_request(q)))

    def test_kart_actual_diagnosis_repair_and_whole_car_recheck(self):
        from decision.repairability import RepairStudy

        s = RepairStudy(KART)
        e = Engine("kart", "A blue go-kart", preferences={}, limits=Limits(external_first=True))
        e.add("kart", s.ldr, s.text)
        r = self.run_local(e)
        self.assertEqual(len(r["searches"]), 1)
        (trace,) = r["searches"]
        self.assertEqual(trace["source_request"], "kart-R0001")
        self.assertEqual([x["category"] for x in trace["findings"]], ["A4a", "A4a"])
        self.assertEqual(len(trace["solutions"]), 9)
        v2 = contract.read(self.folder / "reports/kart-R0002.json")
        self.assertEqual(
            next(c["code"] for c in v2["results"] if c["check"] == "straight_roll"), "ROLL_CHASSIS_CONTACT"
        )
        self.assertEqual(e.pool.current("C01")["version"], 3)
        self.assertEqual(r["candidates"][0]["pending"], ["retention"])
        self.assertEqual(r["reason"], "EVIDENCE_INCOMPLETE")
        self.assertEqual(r["accepted"], [])
        self.assertEqual(len(list((self.folder / "reports").glob("*.json"))), 3)
        self.assertEqual(r["used"]["trials"], 295)
        self.assertEqual(
            [ev["outcome"] for ev in r["events"] if ev["action"] == "REPORT"],
            ["FAILED", "FAILED", "INCOMPLETE"],
        )
        self.assertFalse((self.folder / "accepted").exists())
        self.assertEqual(load(self.folder).result()["requests"], [])
        from pipeline.compare import build, emit

        comparison = build(e, trace)
        self.assertEqual(comparison["current"], 3)
        versions = {v["version"]: v for v in comparison["models"]}
        self.assertIn("straight_roll", versions[2]["full"]["failed"])
        self.assertEqual(versions[3]["full"]["pending"], ["retention"])
        self.assertIn("kart-R0003", emit(e, self.folder)[0].read_text(encoding="utf-8"))
        md = (self.folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("ROLL_CHASSIS_CONTACT", md)
        self.assertIn("PIN_RETENTION_UNVERIFIED", md)
        self.assertIn("A blue go-kart", md)

    def test_failed_second_check_preserves_first_completed_report(self):
        from unittest.mock import patch

        e = Engine("interrupted", "car", preferences={}, limits=Limits(external_first=True))
        e.add("one", GOOD)
        e.add("two", (MODELS / "two-axles.ldr").read_text(encoding="utf-8"))

        def fail_second(path, **kw):
            if path.stem.endswith("0002"):
                raise RuntimeError("interrupted")
            return verify_request(path, **kw)

        with patch("verifier.contract.verify_request", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.run_local(e)
        saved = load(self.folder)
        self.assertTrue((self.folder / "reports/interrupted-R0001.json").is_file())
        self.assertFalse(saved.result()["accepted"])
        self.assertEqual([r["candidate_id"] for r in saved.result()["requests"]], ["C02"])
        # Resume must still finish this same initial batch before making a selection.
        r = self.run_local(saved)
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual([x["outcome"] for x in r["candidates"]], ["ELIGIBLE", "FAILED"])
        self.assertEqual(r["used"]["checks"], 2)

    def test_wrong_report_cannot_be_reused_on_failure(self):
        from unittest.mock import patch

        e = Engine("bad", "car", preferences={}, limits=Limits(external_first=True))
        e.add("one", GOOD)
        with patch(
            "verifier.contract.verify_request",
            return_value={
                "schema_version": "0.1",
                "candidate_id": "C01",
                "version": 1,
                "request_id": "stale",
            },
        ):
            with self.assertRaises(ValueError):
                self.run_local(e)
        saved = load(self.folder)
        self.assertTrue(saved.result()["requests"])
        self.assertFalse(saved.result()["accepted"])
        self.assertEqual(self.run_local(saved)["status"], "DELIVERED")

    def test_old_pending_snapshot_can_use_real_verifier_without_relabeling_raw_report(self):
        e = Engine("old", "A red car", limits=Limits(external_first=True))
        e.add("frame", GOOD)
        self.assertEqual(e.run()["status"], "WAITING")
        from pipeline.files import save

        save(self.folder, e)
        self.assertEqual(self.run_local(load(self.folder))["status"], "DELIVERED")
        self.assertEqual(contract.read(self.folder / "reports/old-R0001.json")["schema_version"], "0.2")
        self.assertEqual(
            contract.read(self.folder / "verifier/old-R0001/report.json")["schema_version"], "0.1"
        )
        self.assertEqual(load(self.folder).result()["status"], "DELIVERED")

    def test_drift_failure_is_not_hidden_by_passing_per_wheel_details(self):
        q = contract.read(MODELS / "straight-roll.request.json")
        r = verify_request(MODELS / "straight-roll.request.json")
        roll = next(x for x in r["results"] if x["check"] == "straight_roll")
        roll.update(status="FAIL", code="YAW_EXCEEDED")
        detail = contract.report_diagnosis(q, r)
        self.assertEqual(detail["findings"][0]["category"], "D5")
        self.assertEqual(detail["classification"]["outcome"], "FAILED")
        self.assertNotIn("PASS", [s["code"] for s in detail["findings"][0]["sources"]])
        roll["evidence"] = [{"status": "PASS", "code": "OK", "part_ids": [1]}]
        (finding,) = contract.report_diagnosis(q, r)["findings"]
        self.assertEqual(finding["category"], "D5")
        self.assertEqual(finding["parts"], [])
        self.assertIsNone(finding["sources"][0]["index"])

    def test_batch_reports_are_saved_before_next_generator_dispatch(self):
        from unittest.mock import patch

        from test_generators import BAD, Samples, draw

        from pipeline.runtime import drive

        gen = Samples(draw(BAD), draw(GOOD))
        e = Engine(
            "restart",
            "A car",
            preferences={},
            sampler=gen,
            limits=Limits(initial=1, resamples=1, external_first=True),
        )
        original = e._draw

        def interrupt_retry(cid=None, *, initial=False):
            if not initial:
                raise KeyboardInterrupt()
            return original(cid, initial=True)

        with patch.object(e, "_draw", side_effect=interrupt_retry), self.assertRaises(KeyboardInterrupt):
            drive(e, self.folder)
        self.assertTrue((self.folder / "reports/restart-R0001.json").is_file())
        old = load(self.folder, sampler=gen)
        self.assertFalse(old.result()["requests"])
        with patch("verifier.contract.verify_request", wraps=verify_request) as verify:
            r = drive(old, self.folder)
            self.assertEqual(verify.call_count, 1)
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual(len(gen.calls), 2)

    def test_view_links_are_local_and_only_for_existing_files(self):
        from pipeline.files import save

        e = Engine("views", "A blue car", preferences={}, limits=Limits(external_first=True))
        e.add("chassis", GOOD)
        self.run_local(e)
        folder = self.folder / "reports/views-R0001.views"
        folder.mkdir()
        (folder / "xp_zp.png").touch()
        save(self.folder, e)
        summary = (self.folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("reports/views-R0001.views/xp_zp.png", summary)
        self.assertNotIn("xm_zm.png", summary)

    def test_missing_optional_renderer_does_not_abort_mechanical_checks(self):
        from unittest.mock import patch

        with (
            patch("verifier.visual.render", side_effect=ImportError("trimesh")),
            patch("verifier.visual.data_dir", return_value=self.folder),
        ):
            glb = self.folder / "glb"
            glb.mkdir()
            for line in GOOD.splitlines():
                if line.startswith("1 "):
                    (glb / (Path(line.split()[-1]).stem + ".glb")).touch()
            e = Engine("visual", "car", preferences={"appearance": {}}, limits=Limits(external_first=True))
            e.add("one", GOOD)
            r = self.run_local(e)
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual(r["candidates"][0]["preferences"], {"appearance": "UNKNOWN"})
        self.assertEqual(r["reports"]["visual-R0001"]["appearance"]["code"], "MISSING_VISUAL_DEPENDENCY")

    def test_requested_visual_scoring_can_report_missing_dependencies(self):
        from unittest.mock import patch

        from verifier.visual import MODEL, appearance

        model = self.folder / "models" / MODEL
        model.mkdir(parents=True)
        (model / "model.safetensors").touch()
        views = [({"visible_pixels": 100}, [(0, 4, 100)])]
        with (
            patch("verifier.visual.data_dir", return_value=self.folder),
            patch("verifier.visual.siglip_scores", side_effect=ImportError("torch")),
        ):
            row = appearance({"description": "car"}, [], views)
        self.assertEqual((row["status"], row["code"]), ("UNKNOWN", "MISSING_VISUAL_DEPENDENCY"))
