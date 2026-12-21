"""机械特征只读原车，不使用续写结果。"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from decision import mechanical_features as mf

MODELS = Path(__file__).parent / "models"
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")
TRUCK = (MODELS / "n09-12203-0.path").read_text(encoding="utf-8")


class WheelTests(unittest.TestCase):
    def test_root_tyre_duplicate_connections_and_unknown_support(self):
        names = ["tyre t", "wheel rim r", "plate p"]
        fixed = dict(parts=[1, 0], kind="fixed", family="fixed")
        edge = dict(parts=[1, 2], kind="unknown", family="axle")
        matched, missing = mf.wheel_sets(names, [fixed, fixed, edge])
        self.assertEqual(missing, [])
        self.assertEqual(matched, [(1, 0, None)])
        edge["kind"] = "fixed"  # 支承件可识别，不能因此推断可转
        self.assertEqual(mf.wheel_sets(names, [fixed, edge])[0], [(1, 0, 2)])
        self.assertEqual(mf.wheel_sets(names, [fixed, edge, dict(
            parts=[2, 1], kind="pivot", family="hinge")])[0], [(1, 0, 2)])

    def test_ambiguous_tyre_is_not_counted_twice(self):
        names = ["tyre t", "wheel rim r", "wheel rim s"]
        edges = [dict(parts=[i, 0], kind="fixed", family="fixed") for i in (1, 2)]
        self.assertEqual(mf.wheel_sets(names, edges), ([], [0, 1, 2]))

    def test_gap_is_projected_ignores_far_side_and_skew(self):
        a = dict(center_ldu=[0, 0, 0], axis=[0, 0, 1], radius_ldu=18, half_width_ldu=10)
        b = dict(a, center_ldu=[24, 32, .5], axis=[0, 0, -1])
        self.assertAlmostEqual(mf.spacing(a, b)["gap_ldu"], 4)
        self.assertIsNone(mf.spacing(a, dict(b, center_ldu=[1, 0, 40])))
        self.assertIsNone(mf.spacing(a, dict(b, axis=[1, 0, 0])))

    def test_rigid_move_preserves_internal_and_external_conflicts(self):
        domains = mf.rigid_domains([None, 0, 1, 1, 0], [(1, 2), (2, 4), (0, 4)])
        one = next(x for x in domains if x["root"] == 1)
        self.assertEqual(one["parts"], [1, 2, 3])
        self.assertEqual(one["crossing"], [[2, 4]])
        self.assertEqual(one["unchanged"], [[1, 2], [0, 4]])
        self.assertFalse(one["covers_all"])
        self.assertEqual(mf.rigid_domains([None, 0], []), [])
        with self.assertRaises(ValueError):
            mf.rigid_domains([None, 2, 1], [(1, 2)])

    def test_invalid_cut(self):
        for k in (0, 16, True, 3.1):
            with self.assertRaises(ValueError):
                mf.analyze(KART, [k])
        with self.assertRaises(ValueError):
            mf.analyze(KART+"bad\n", [12])

    def test_truck_accessories(self):
        d = mf.analyze(TRUCK, [6, 1, 7])
        json.dumps(d, allow_nan=False)
        self.assertEqual([(p["rim"], p["tyre"], p["support"]) for p in d["wheels"]],
                         [(2, 3, 1), (4, 5, 1), (7, 8, 1), (10, 11, 1)])
        self.assertEqual(d["min_gap_ldu"], min(p["gap_ldu"] for p in d["lanes"]))
        self.assertAlmostEqual(d["min_gap_ldu"], 4, delta=.02)
        self.assertEqual(d["direct_hits"], 0)
        self.assertEqual(d["support_hits"], 2)
        self.assertEqual([s["wheel_count"] for s in d["supports"]], [4])
        self.assertEqual(d["cuts"][0]["next_role"], "other")
        self.assertEqual(d["rotation_pass"], 4)
        self.assertEqual(d["mechanism"], "UNKNOWN")
        a, b, later = d["cuts"]
        self.assertEqual((a["complete"], a["split"], a["both_supports_kept"]), (2, 0, 0))
        self.assertEqual(a["cross_hits"], 2)
        self.assertEqual(a["single_move_roots"], [])
        self.assertEqual(a["max_crossing"], 2)
        self.assertEqual(b["complete"], 0)
        self.assertEqual(later["locked_pairs"], [[1, 6]])

    def test_kart_positions(self):
        d = mf.analyze(KART, [12, 11, 10, 7, 13, 5])
        self.assertEqual(d["direct_hits"], 2)
        self.assertEqual(d["rotation_pass"], 0)
        self.assertEqual(d["rotation_fail"], 4)
        self.assertEqual([(s["part"], s["wheel_count"], s["stud_links"]) for s in d["supports"]],
                         [(5, 2, 4), (10, 2, 4)])
        self.assertEqual([x["next_role"] for x in d["cuts"][:3]], ["tyre", "rim", "support"])
        self.assertEqual([l["tyres"] for l in d["lanes"]], [[7, 14], [9, 12]])
        for pair in d["lanes"]:
            self.assertAlmostEqual(pair["distance_ldu"], 40)
            self.assertAlmostEqual(pair["gap_ldu"], -4, delta=.02)
            self.assertAlmostEqual(pair["depth_ldu"], 2.84, delta=.01)
        a, b, c, e, late, both = d["cuts"]
        self.assertEqual([u["single_move_roots"] for u in (a, b, c, both)], [[], [], [10], [5, 10]])
        self.assertEqual([u["max_crossing"] for u in (a, b, c, both)], [1, 1, 2, 2])
        self.assertEqual(next(u for u in d["rigid_moves"] if u["root"]==5)["parts"], [5,6,7,8,9])
        self.assertEqual((a["complete"], a["split"], a["both_supports_kept"]), (2, 1, 2))
        self.assertEqual((b["complete"], b["split"], b["both_supports_kept"]), (2, 0, 2))
        self.assertEqual(c["both_supports_kept"], 0)
        self.assertEqual(e["editable_tyres"], [7, 9, 12, 14])
        self.assertEqual(late["locked_pairs"], [[9, 12]])

    def test_unknown_geometry_is_not_clear(self):
        with patch.object(mf, "_envelope", return_value=None):
            d = mf.analyze(KART, [12])
        self.assertIsNone(d["min_gap_ldu"])
        self.assertEqual(d["direct_hits"], 2)
        self.assertEqual(d["unknown_geometry"], [7, 9, 12, 14])
