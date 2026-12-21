"""固定四轮车综合报告、阶段一结果和当前有效请求。"""

import itertools
import unittest
from copy import deepcopy
from pathlib import Path

MODELS = Path(__file__).parent / "models"


class ContractTests(unittest.TestCase):
    def setUp(self):
        from decision import contract

        self.c = contract
        self.q = contract.request("C01", 1, "R01", "m.ldr", "A red car")
        self.r = complete(self.q)

    def test_task_and_priority(self):
        self.assertEqual((len(self.q["required"]), len(self.q["preferred"])), (13, 2))
        for status in itertools.product(("PASS", "FAIL", "UNKNOWN", "SKIPPED"), repeat=3):
            for row, value in zip(self.r["results"][:3], status, strict=True):
                row["status"] = value
            self.r["results"][-1]["status"] = "FAIL"
            wanted = "FAILED" if "FAIL" in status else "ELIGIBLE" if set(status) == {"PASS"} else "INCOMPLETE"
            self.assertEqual(self.c.assess(self.q, self.r)["outcome"], wanted)

    def test_invalid_or_mismatched_reports(self):
        for key, value in (
            ("request_id", "old"),
            ("version", True),
            ("candidate_id", "stranger"),
            ("unsupported", []),
            ("schema_version", "0.1"),
        ):
            with self.assertRaises(ValueError):
                self.c.assess(self.q, dict(self.r, **{key: value}))
        rows = self.r["results"]
        for malformed in (
            rows[:-1],
            [*rows, rows[0]],
            [dict(rows[0], status="err"), *rows[1:]],
            [dict(rows[0], evidence=[{"status": "FAIL"}]), *rows[1:]],
            [dict(rows[0], evidence=[{"part_ids": [True]}]), *rows[1:]],
        ):
            with self.assertRaises(ValueError):
                self.c.assess(self.q, dict(self.r, results=malformed))
        with self.assertRaises(ValueError):
            self.c.assess(dict(self.q, required={}), self.r)
        with self.assertRaises(ValueError):
            self.c.loads('{"version":2,"version":1}')
        with self.assertRaises(ValueError):
            self.c.loads('{"value": NaN}')

    def test_stage_one_pass_is_not_eligibility(self):
        from verifier import verify

        native = verify((MODELS / "two-axles.ldr").read_text(), required_wheels=4)
        self.assertEqual(native["status"], "PASS")
        result = self.c.stage_summary(native)
        self.assertEqual(result["outcome"], "INCOMPLETE")
        self.assertEqual(set(result["missing"]), {"stability", "ground_contact", "straight_roll"})
        self.assertNotIn("results", result)

    def test_malformed_or_contradictory_evidence_must_not_approve(self):
        for details in (
            {"first_blocked_deg": 12},
            {"first_blocked_deg": 0},
            {"status": "FAIL"},
            {"part_ids": [3, 3]},
            {"depends_on": 1},
        ):
            r = deepcopy(self.r)
            next(x for x in r["results"] if x["check"] == "sweep")["evidence"] = [details]
            with self.subTest(details=details), self.assertRaises(ValueError):
                self.c.assess(self.q, r)
        for code, angle in (("INITIAL_INTERFERENCE", 4), ("ROTATION_BLOCKED", 0)):
            r = complete(self.q, sweep="FAIL")
            row = next(x for x in r["results"] if x["check"] == "sweep")
            row.update(code=code, evidence=[{"part_ids": [1, 2], "first_blocked_deg": angle}])
            with self.assertRaises(ValueError):
                self.c.assess(self.q, r)

    def test_skips_and_unknowns_are_explained_and_not_converted_to_failures(self):
        r = complete(
            self.q,
            stability="UNKNOWN",
            ground_contact="SKIPPED",
            straight_roll="SKIPPED",
            retention="UNKNOWN",
            appearance="FAIL",
        )
        for row in r["results"]:
            if row["check"] == "retention":
                row["code"] = "UNSUPPORTED_RETENTION"
            if row["check"] in ("ground_contact", "straight_roll"):
                row["evidence"] = [{"depends_on": "stability"}]
        d = self.c.report_diagnosis(self.q, r)
        self.assertEqual(d["findings"], [])
        self.assertEqual(d["preferences"]["appearance"], "FAIL")
        self.assertEqual([x["category"] for x in d["uncertainties"]], ["U3", "UNKNOWN", "U4", "U4"])
        self.assertEqual(d["uncertainties"][-1]["depends_on"], ["stability"])

    def test_contact_is_one_finding_and_positive_angle_is_separate(self):
        for key in ("static_collision", "sweep"):
            row = next(r for r in self.r["results"] if r["check"] == key)
            row.update(
                status="FAIL", code="COLLISION", evidence=[{"part_ids": [9, 12], "penetration_ldu": 2.8}]
            )
        row["evidence"][0].update(part_ids=[12, 9], first_blocked_deg=0)
        row["evidence"].append({"part_ids": [12, 9], "first_blocked_deg": 4})
        diag = self.c.report_diagnosis(self.q, self.r, count=15)
        self.assertEqual({v["category"] for v in diag["findings"]}, {"A4", "C3"})
        self.assertEqual(len(next(x for x in diag["findings"] if x["category"] == "A4")["sources"]), 2)
        with self.assertRaises(ValueError):
            self.c.report_diagnosis(self.q, self.r, count=12)
        row["evidence"][0]["first_blocked_deg"] = -1
        with self.assertRaises(ValueError):
            self.c.assess(self.q, self.r)


def complete(request, **states):
    """模拟队友完整接口，不能用于证明某个实际装配通过物理试验。"""
    report = {k: request[k] for k in ("candidate_id", "request_id", "version", "schema_version")}
    report["results"] = [
        {"check": k, "status": states.get(k, "PASS"), "code": "SAMPLE", "reason": "接口测试", "evidence": []}
        for k in [*request["required"], *request["preferred"]]
    ]
    return report


class PoolTests(unittest.TestCase):
    def setUp(self):
        from candidate_pool.ledger import Pool

        self.pool = Pool("demo", "A car")
        self.cid, self.v = self.pool.register("one", "1 4 geometry", None)
        self.q = self.pool.issue(self.cid)

    def test_immutable_reports_and_late_results(self):
        q = self.q
        orig = complete(q, retention="UNKNOWN")
        self.pool.receive(orig)
        orig["results"][0]["status"] = "FAIL"
        self.assertEqual(self.pool.current(self.cid)["classification"]["outcome"], "INCOMPLETE")
        self.assertEqual(self.pool.current(self.cid)["report"]["results"][0]["status"], "PASS")
        q2 = self.pool.issue(self.cid, evidence="new axle measurement")
        self.assertEqual(q2["version"], 1)
        self.assertNotEqual(q2["request_id"], q["request_id"])
        self.assertFalse(self.pool.receive(complete(q)))
        self.assertIsNone(self.pool.current(self.cid)["classification"])
        self.pool.receive(complete(q2, sweep="FAIL"))
        self.assertFalse(self.pool.receive(complete(q2)))
        self.assertEqual(self.pool.current(self.cid)["classification"]["failed"], ["sweep"])
        self.assertEqual(self.pool.revise(self.cid, 1, "model2", None, "LOCAL_REPAIR"), 2)
        q3 = self.pool.issue(self.cid)
        self.assertFalse(self.pool.receive(complete(q2)))
        self.assertEqual(self.pool.current(self.cid)["request"], q3)
        self.assertEqual(self.pool.current(self.cid)["parent_version"], 1)
        self.assertEqual(self.pool.current(self.cid)["version"], 2)
        self.assertIsNone(self.pool.current(self.cid)["report"])

    def test_invalid_input_has_no_effect_and_no_repeat_queries(self):
        snapshot = deepcopy(self.pool.state)
        with self.assertRaises(ValueError):
            self.pool.receive(dict(complete(self.q), results=[]))
        self.assertEqual(self.pool.state, snapshot)
        with self.assertRaises(ValueError):
            self.pool.issue(self.cid)
        self.pool.receive(complete(self.q, retention="UNKNOWN"))
        with self.assertRaises(ValueError):
            self.pool.issue(self.cid)
        q2 = self.pool.issue(self.cid, evidence="calibration")
        self.pool.receive(complete(q2, retention="UNKNOWN"))
        with self.assertRaises(ValueError):
            self.pool.issue(self.cid, evidence="calibration")

    def test_duplicate_sources_and_color_and_roundtrip(self):
        self.assertEqual(self.pool.register("two", "1 4 geometry", None), (self.cid, 1))
        self.assertNotEqual(self.pool.register("blue", "1 1 geometry", None)[0], self.cid)
        import json

        from candidate_pool.ledger import Pool

        other = Pool.restore(json.loads(json.dumps(self.pool.state)))
        self.assertEqual(other.current(self.cid)["request"], self.q)
        self.assertEqual(len(other.state["candidates"]), 2)
        self.assertTrue(other.receive(complete(self.q)))
        self.assertEqual(other.current(self.cid)["classification"]["outcome"], "ELIGIBLE")
