"""首件预警的概率质量和几何检查不使用任何历史复验标签。"""
import math
from pathlib import Path
import unittest
from importlib.util import find_spec

from decision import first_action as fa

MODELS = Path(__file__).parent / "models"
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")
TRUCK = (MODELS / "n09-12203-0.path").read_text(encoding="utf-8")


class FirstActionTests(unittest.TestCase):
    def test_spellings_cause_the_same_interference(self):
        for u in "ab":
            for v in "ab":
                action = f"m tyre 6.4 75x8 shallow offset tread | black\nl fixed g in {u} {v}\n"
                result = fa.check_action(KART, 12, action)
                self.assertEqual(result.pairs, ((9, 12),))
                self.assertEqual(result.state, "collision")
        safe = "g wheel rim 8x8 notched hole, reinforced back | light bluish grey\nb hinge d in c a regular 270\n"
        self.assertEqual(fa.check_action(TRUCK, 6, safe).state, "clear")
        self.assertEqual(fa.check_action(TRUCK, 6, "x\ny\n").state, "unknown")
        for keep in (0, -1, 13):
            with self.assertRaises(ValueError):
                fa.check_action(TRUCK, keep, safe)

    def test_mutually_exclusive_token_paths_with_unexplored_mass(self):
        entries = [fa.Branch((1, 2), .4, "collision"), fa.Branch((1, 3), .1, "collision"),
                   fa.Branch((2,), .2, "unknown"), fa.Branch((3,), .2, "clear")]
        bound = fa.summarize(entries)
        self.assertAlmostEqual(bound.collision_mass, .5)
        self.assertAlmostEqual(bound.unresolved, .3)
        self.assertAlmostEqual(bound.clear_mass, .2)
        self.assertAlmostEqual(bound.upper_if_same_sampler, .5)
        self.assertFalse(bound.warning)
        self.assertEqual(fa.summarize([]).upper_if_same_sampler, 1)
        self.assertTrue(fa.summarize([fa.Branch((4,), .95, "collision")]).warning)
        for entry in (fa.Branch((1,), .05, "clear"), fa.Branch((1, 2), .01, "collision"),
                      fa.Branch((1, 2, 3), .01, "collision"), fa.Branch((9,), .2, "clear")):
            with self.assertRaises(ValueError):
                fa.summarize(entries + [entry])
        for tokens, mass, state in (((), .1, "clear"), ((0,), math.nan, "clear"),
                                    ((1,), -.1, "clear"), ((4,), .1, "PASS")):
            with self.assertRaises(ValueError):
                fa.summarize([fa.Branch(tokens, mass, state)])

    def test_frozen_reference_paths(self):
        for car, keep, target_p, count in (("n10-12101-0", 12, 1., 4),
                                           ("n09-12203-0", 6, .01858, 13)):
            rows = fa.load_example(car)
            self.assertEqual(len(rows), count)
            self.assertTrue(all(v["keep"] == keep for v in rows))
            q = fa.replay((MODELS / (car + ".path")).read_text(encoding="utf-8"), rows)
            self.assertAlmostEqual(q.collision_mass, target_p, places=5)
            self.assertEqual(q.warning, car == "n10-12101-0")
        with self.assertRaises(ValueError):
            fa.load_example("other")
        with self.assertRaises(ValueError):
            fa.replay(TRUCK, fa.load_example("n10-12101-0"))

    def test_branch_expansion_keeps_unconditional_mass(self):
        dist = [[(1, .3), (2, .4), (3, .2), (4, .1)]]
        pending = [((), 1.)]
        parts, rest = fa.expand(pending, dist, {3}, lambda t: {1: "x\ny\n", 2: "p", 4: "j"}[t[-1]], 1)
        self.assertEqual(parts, [("x\ny\n", .3, (1,))])
        self.assertEqual(rest, [((2,), .4)])
        parts, rest = fa.expand(rest, [[(8, .25), (9, .75)]], {9}, lambda t: "f\nb\nz\n", 1)
        self.assertEqual(parts, [("f\nb\n", .1, (2, 8))])
        self.assertEqual(rest, [])
        for dist in ([[(1, .6), (1, .4)]], [[(1, .8), (2, .3)]], [[(1, -.1)]]):
            with self.assertRaises(ValueError):
                fa.expand([((), 1.)], dist, set(), str, 8)

    @unittest.skipUnless(find_spec("torch") and find_spec("transformers"), "optional generator")
    def test_live_decode_keeps_prefix_and_counts_early_stop_as_unknown(self):
        import torch
        from types import SimpleNamespace
        from decision import first_action_model as live

        class Tokenizer:
            def encode(self, text, add_special_tokens=False):
                return [8] if text == "\n" else [7]

            def decode(self, ids, skip_special_tokens=True):
                return {(7, 8): "original\nx\n", (1,): "part\n", (1, 2): "part\nedge\n"}[tuple(ids)]

        class Model:
            generation_config = SimpleNamespace(eos_token_id=[3])
            device = "cpu"

            def __call__(self, data, **kwargs):
                first = data.tolist() == [[7, 8]]
                values = [-100., 0., -100., 0.] if first else [-100., -100., 0., -100.]
                return SimpleNamespace(logits=torch.tensor([[values]]),
                                       past_key_values=SimpleNamespace(reorder_cache=lambda ids: None))

        self.assertEqual(live.paths(Model(), Tokenizer(), "original\nx\n"),
                         [("part\nedge\n", .5, (1, 2))])
        self.assertEqual(live.paths(Model(), Tokenizer(), "original\nx\n", limit=1), [])
