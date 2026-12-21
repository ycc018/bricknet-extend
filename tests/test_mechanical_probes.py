"""受控修改实验的端点、保持区与容差。"""
import unittest
from decision import mechanical_probes as mp


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truck, cls.kart = mp.examples()

    def test_remove_checks_references_and_keeps_physical_prefix(self):
        truck = self.truck
        with self.assertRaises(ValueError):
            mp.remove_leaves(truck, [1])
        after = mp.remove_leaves(truck, [6, 9])
        self.assertEqual(mp.common_prefix(truck, after), 6)
        self.assertEqual(len(after.parts), 11)
        result = mp.static(after)
        self.assertEqual(result["pairs"], [])
        self.assertEqual(mp.static(mp.remove_leaves(truck, [6]))["pairs"], [[1, 8], [8, 11]])

    def test_tyre_options_and_controls(self):
        self.assertEqual(mp.tyre_options(self.kart, 12), ["50951", "51011", "92409"])
        with self.assertRaises(ValueError):
            mp.retyre(self.kart, {12: "30028b"})
        with self.assertRaises(ValueError):
            mp.tyre_options(self.kart, 11)
        mixed = mp.retyre(self.kart, {12: "50951", 14: "50951"})
        self.assertEqual(mp.common_prefix(self.kart, mixed), 12)
        s = mp.static(mixed)
        self.assertEqual(s["pairs"], [])
        self.assertEqual(s["tight_pairs"], [[7, 14], [9, 12]])
        self.assertAlmostEqual(s["max_depth_ldu"], .918, delta=.005)
        self.assertEqual(mp.static(mp.retyre(self.kart, {7: "50951", 9: "50951",
                                                        12: "50951", 14: "50951"}))["tight_pairs"], [])

    def test_move_preserves_prefix_not_fault_count(self):
        move = mp.stud_move(self.kart, 10, (8, 3, 90))
        self.assertEqual(mp.common_prefix(self.kart, move), 10)
        self.assertEqual(mp.static(move)["pairs"], [[0, 10]])
        fixed = mp.stud_move(mp.stud_move(self.kart, 10, (10, 3, 90)), 1, (0, 4, 0))
        self.assertEqual(mp.common_prefix(self.kart, fixed), 1)
        self.assertEqual(mp.static(fixed)["pairs"], [])

    def test_mount_pose_dedup(self):
        self.assertEqual(len(mp.stud_options(self.kart, 10)), 84)
        self.assertEqual(len(mp.stud_options(self.kart, 5)), 84)

    def test_same_distance_opposite_side_and_fewer_studs(self):
        alternative = mp.stud_move(self.kart, 5, (0, 3, 90))
        self.assertEqual(mp.common_prefix(self.kart, alternative), 5)
        self.assertEqual(mp.changed_poses(self.kart, alternative), [5, 6, 7, 8, 9])
        self.assertEqual(mp.static(alternative)["tight_pairs"], [])
        d = mp.analyze(mp._decode(alternative)[0], [])
        self.assertAlmostEqual(d["lanes"][0]["distance_ldu"], 60)
        self.assertEqual(d["supports"][0]["stud_links"], 2)

    def test_next_tyre_replay(self):
        opts = mp.next_tyre(self.kart, 12)
        self.assertEqual([z["stem"] for z in opts if z["state"] == "clear"], ["50951"])
        self.assertEqual(len(opts), 3)
        self.assertEqual(mp.next_tyre(self.kart, 11), [])
        self.assertEqual(mp.next_tyre(self.truck, 6), [])
        with self.assertRaises(ValueError):
            mp.next_tyre(self.kart, 14)
