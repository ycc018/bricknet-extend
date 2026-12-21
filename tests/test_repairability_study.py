"""以静态编辑结果作回顾对照。严格区分尝试上限、已证明可修和未查完。"""
import unittest
from dataclasses import replace
from pathlib import Path

from decision import repairability_study as rs


class StudyTests(unittest.TestCase):
    def test_frozen_coverage(self):
        rows = rs.ms.ps.read(Path(rs.__file__).with_name("repairability.positions.csv"))
        self.assertEqual(len(rows), 80)
        self.assertEqual(sum(int(r["trials"]) for r in rows), 12730)
        self.assertEqual(sum(int(r["hits"]) for r in rows), 77)
        self.assertEqual(sum(r["minimum"] == "1" for r in rows), 7)
        self.assertEqual(sum(r["minimum"] == "2" for r in rows), 14)
        self.assertEqual(sum(not r["minimum"] and int(r["hits"]) > 0 for r in rows), 21)
        self.assertEqual(sum(r["status"] == "found" and int(r["hits"]) == 0 for r in rows), 10)
        self.assertEqual(len({r["case"] for r in rows if r["status"] == "found"}), 14)

    def test_distance_flags_do_not_encode_success_or_missing_evidence(self):
        self.assertEqual(rs.indicators(dict(status="found", minimum=2, hits=0)), [0, 1, 0])
        self.assertEqual(rs.indicators(dict(status="blocked", minimum=None, hits=3)), [0, 0, 1])
        self.assertEqual(rs.indicators(dict(status="over_limit", minimum=None)), [0, 0, 0])
        with self.assertRaises(ValueError):
            rs.indicators(dict(status="unknown", minimum=None))

    def test_holdout_cannot_see_outcomes_for_its_own_description(self):
        raw, features = rs.ms.dataset()
        data = rs.ms.main_cohort(raw)
        rows = [dict(case=h.profile.case, arm=h.profile.arm, keep=h.profile.keep,
                     status="found", minimum=i%2+1) for i, h in enumerate(data)]
        group = data[0].profile.group
        altered = [replace(h, hits=h.attempts-h.hits) if h.profile.group == group else h for h in data]
        before = rs.predict(data, features, rows)
        after = rs.predict(altered, features, rows)
        for h in data:
            if h.profile.group == group:
                key = h.profile.case, h.profile.arm
                self.assertEqual(before[key], after[key])
        with self.assertRaises(ValueError):
            rs.predict(data, features, [*rows[:-1], rows[0]])

    def test_search_is_blind_to_random_outcomes(self):
        rows = rs.cohort()
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({r["group"] for r in rows}), 19)
        self.assertTrue(all(set(r) == {"case", "A", "B", "text", "group"} for r in rows))
        self.assertFalse(any(r["case"].startswith("w-") for r in rows))

    def test_join_must_match_positions_and_not_turn_unknown_into_failure(self):
        records = [dict(case=c["case"], arm=a, keep=c[a], status="unknown",
                        minimum=None, lower_bound=1, trials=0) for c in rs.cohort() for a in "AB"]
        joined = rs.join(records)
        self.assertEqual(sum(row["attempts"] for row in joined), 1104)
        self.assertEqual(rs.tabulate(joined)[0]["status"], "unknown")
        self.assertEqual(rs.tabulate(joined)[0]["cuts"], 80)
        with self.assertRaises(ValueError):
            rs.join(records[1:])
        with self.assertRaises(ValueError):
            rs.join(records + records[:1])
        with self.assertRaises(ValueError):
            rs.join([dict(records[0], keep=999), *records[1:]])

    def test_one_more_edit_cannot_raise_minimum(self):
        easy = dict(status="found", minimum=1)
        hard = dict(status="found", minimum=2)
        no = dict(status="over_limit", minimum=None)
        maybe = dict(status="unknown", minimum=None)
        self.assertTrue(rs.monotone(hard, easy))
        self.assertTrue(rs.monotone(no, easy))
        self.assertTrue(rs.monotone(easy, maybe))
        self.assertFalse(rs.monotone(easy, hard))
        self.assertFalse(rs.monotone(easy, no))
