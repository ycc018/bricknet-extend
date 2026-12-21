"""检查先验预警与真正续写之间的对应关系。"""
import unittest

from decision import first_action_study as report


class FirstActionStudyTests(unittest.TestCase):
    def test_selected_is_a_choice_for_the_whole_original_not_one_choice_per_seed(self):
        rows = [dict(study="x", case="v", arm=a, keep="2" if a == "A" else "1", seed=str(i),
                     q=".97" if a == "A" else ".2", flag=int(a == "A"), selected=int(a == "B"),
                     first="collision" if a == "A" else "clear", collision=int(a == "A"),
                     hit=int(a == "B" and i == 1), error="", tokens=10 + i)
                for a in "AB" for i in (1, 2)]
        stats = report.statistics(rows, 2)
        self.assertEqual(stats["selected"].hits, 1)
        self.assertEqual(stats["selected"].tokens, 23)
        self.assertEqual(stats["A"].collisions, 2)
        self.assertEqual(stats["warned"].attempts, 2)
        self.assertEqual(stats["B"].attempts, 2)
        self.assertEqual(stats["all"].positions, 2)
        for change in ({"selected": 1}, {"q": .7}, {"first": "clear"}, {"hit": 1}, {"seed": 2},
                       {"keep": 1}, {"tokens": 0}):
            with self.assertRaises(ValueError):
                report.statistics([dict(rows[0], **change)] + rows[1:], 2)
        with self.assertRaises(ValueError):
            report.statistics(rows[:-1], 2)

    def test_replay_investigation_and_unselected_cars(self):
        tables = report.archive()
        self.assertEqual(tables["discovery"]["warned"].collisions, 60)
        self.assertEqual(tables["discovery"]["all"].hits, 9)
        self.assertEqual(tables["extra"]["warned"].positions, 0)
        self.assertEqual(tables["extra"]["A"].hits, 1)
        self.assertEqual(tables["extra"]["B"].hits, 9)
        self.assertEqual(tables["wheel"]["warned"].positions, 7)
        self.assertEqual(tables["wheel"]["all"].attempts, 120)
