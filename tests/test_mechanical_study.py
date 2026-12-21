import unittest
from decision import mechanical_study as ms
from decision import probability_study as ps


class MechanicalStudyTests(unittest.TestCase):
    def test_rebuild_frozen_example_and_check_single_move(self):
        models = ms.load_models()
        self.assertEqual(len(models), 52)
        kart = next(m for m in models if m["case"] == "n10-12101-0")
        features = ms.dataset()[1]
        d, rows = ms.extract(kart)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row, features[kart["case"], row["arm"]])
        self.assertEqual(ms.reachable_moves(d, 12), [])
        self.assertEqual(ms.reachable_moves(d, 5), [5, 10])
        with self.assertRaises(ValueError):
            ms.extract(dict(kart, A=13))

    def test_split_and_frozen_inputs(self):
        cases, features = ms.dataset()
        self.assertEqual(len(cases), 104)
        self.assertEqual(sum(x.attempts for x in cases), 1272)
        study = ms.main_cohort(cases)
        self.assertEqual(len(study), 80)
        self.assertEqual(sum(x.attempts for x in study), 1104)
        self.assertEqual(len({x.profile.group for x in study}), 19)
        self.assertFalse(any(x.profile.case.startswith("w-") or x.profile.case in ms.EXAMPLES
                             for x in study))
        kart = features["n10-12101-0", "A"]
        self.assertEqual(ms.flags(kart), (1, 1, 1, 1))
        self.assertEqual(ms.flags(features["n09-12203-0", "A"]), (0, 0, 0, 0))
        self.assertEqual(ms.flags(dict(kart, gap_ldu="", both_supports_kept="")), (1, None, 1, None))

    def test_exact_baseline_and_no_label_leakage(self):
        cases, features = ms.dataset()
        study = ms.main_cohort(cases)
        key = ("c00-3607-0", "A")
        p = ms.cross_validate(study, features)
        test = next(x.profile for x in study if (x.profile.case, x.profile.arm) == key)
        train = [x for x in study if x.profile.group != test.group]
        self.assertAlmostEqual(p[key]["base"], ps.forecast(train, test, "structure"), places=6)
        changed = [ps.History(x.profile, x.attempts, x.attempts-x.hits)
                   if x.profile.group == test.group else x for x in study]
        self.assertEqual(p[key], ms.cross_validate(changed, features)[key])
        with self.assertRaises(ValueError):
            ms.cross_validate([x for x in study if x.profile.group == test.group], features)
