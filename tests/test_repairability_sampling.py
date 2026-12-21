"""两车续写干预的实验单位、预算和原车保护。"""
import unittest
from collections import Counter

import bricknet as bn
from decision import repairability_sampling as sample


class SamplingTests(unittest.TestCase):
    def test_balanced_arms_and_clear_interventions(self):
        arms = sample.arms()
        self.assertEqual(len(arms), 6)
        counts = Counter()
        for j, seed in enumerate(sample.SEEDS):
            items = sample.batch(arms, seed)
            self.assertEqual(len(items), 24)
            self.assertEqual(items[0]["name"], arms[j]["name"])
            counts.update(x["name"] for x in items)
        self.assertEqual(set(counts.values()), {24})
        for free, forced in zip(arms[::2], arms[1::2]):
            self.assertEqual(free["base"], forced["base"])
            self.assertFalse(free["forced"])
            self.assertEqual(len(forced["forced"].splitlines()), 2)
            self.assertEqual("clear", forced["state"])

    def test_charge_manually_fixed_tokens_against_cap(self):
        self.assertEqual(sample.trim([1, 2, 3, 4, 5], {4, 6}, 5, 2), ([1, 2, 3], True))
        self.assertEqual(sample.trim([1, 2, 3, 4, 5], {4, 6}, 6, 2), ([1, 2, 3, 4], False))
        self.assertEqual(sample.trim([1, 6, 6], {4, 6}, 5, 0), ([1, 6], False))
        with self.assertRaises(ValueError):
            sample.trim([1], {0}, 2, 2)
        with self.assertRaises(ValueError):
            sample.trim([1], {0}, 2, 0)

    def test_preserve_zero_probability_and_censored_outputs(self):
        self.assertEqual(sample.path_mass([[(2, .2)], [(4, .9)]], [2, 3]), (0., 1))
        p, j = sample.path_mass([[(2, .2)], [(4, .9)]], [2, 4])
        self.assertAlmostEqual(p, .18)
        self.assertIsNone(j)
        with self.assertRaises(ValueError):
            sample.path_mass([[(1, .9)]], [1, 2])

    def test_two_repairs_needed_to_finish_kart_and_never_count_truncation(self):
        _, kart = sample.mp.examples()
        item = sample.arms()[3]

        def run(tree, truncated=False):
            extra = "".join(bn.serialize_tree(tree).splitlines(keepends=True)[25:])
            return sample.evaluate(dict(**item, seed=0, slot=0, tokens=100, paid=10,
                                        truncated=truncated, continuation=extra))

        partial = run(kart)
        self.assertEqual((partial["clear"], partial["hit"], partial["parsed"]), (1, 0, 1))
        complete = sample.mp.retyre(kart, {12: "50951", 14: "50951"})
        result = run(complete)
        self.assertEqual((result["hit"], result["mechanism"]), (1, "UNKNOWN"))
        self.assertEqual(result["tyres"], "51011,51011,50951,50951")
        cut = run(complete, True)
        self.assertEqual((cut["hit"], cut["parsed"], cut["reason"]), (0, 0, "truncated"))
        s, = sample.summarize([partial, result, result, cut])
        self.assertEqual((s["n"], s["hits"], s["unique_pass"], s["truncated"]), (4, 2, 1, 1))

    def test_archived_samples_and_restoring_last_seat(self):
        rows = sample.archived()
        self.assertEqual(len(rows), 144)
        self.assertEqual(Counter(x["name"] for x in rows), {x["name"]: 24 for x in sample.arms()})
        self.assertEqual(sum(x["truncated"] for x in rows), 2)
        row = next(x for x in rows if x["name"] == "K12-fixed")
        checks = sample.tail_check(row)
        self.assertEqual((checks["only_12"], checks["stop_15"], checks["seat"]), (0, 1, 1))
        with self.assertRaises(ValueError):
            sample.tail_check(rows[0])
        with self.assertRaises(ValueError):
            sample.tail_check(dict(row, continuation=""))

    def test_raw_batch_guards(self):
        arms = sample.arms()
        items = sample.batch(arms, sample.SEEDS[0])
        rows = [dict(**x, slot=i, seed=sample.SEEDS[0], cap=sample.CAP, params=sample.PARAMS,
                     tokens=90, paid=12 if x["forced"] else 0, truncated=False, continuation="")
                for i, x in enumerate(items)]
        sample.validate(rows, items, sample.SEEDS[0])
        for invalid in [rows[1:], [dict(rows[0], paid=10), *rows[1:]],
                        [dict(rows[0], truncated=True), *rows[1:]]]:
            with self.assertRaises(ValueError):
                sample.validate(invalid, items, sample.SEEDS[0])
