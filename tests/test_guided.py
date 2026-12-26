"""Explicit features fixed in the prefix must never count towards neural contributions."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from generators import resolve
from generators.guided import prepare
from generators.hybrid import assemble
from requirements_parser.details import inspect_details

KART = "A red two-seat go-kart with a steering wheel and four rubber tires."
SPORT = "A low orange racing car with a small rear wing and four black wheels."


class Guided(unittest.TestCase):
    def test_frozen_draws_cannot_add_extra_kart_seats_or_close_the_pickup_bed(self):
        from experiments.fresh_vehicles import GUIDED_ARCHIVE, read_draws
        from generators.hybrid import MIN_BODY

        samples = read_draws(GUIDED_ARCHIVE, guided=True)
        rejected = set()
        for sample in samples:
            info = prepare(sample["prompt"], sample["seed"])
            if info["kind"] not in {"kart", "pickup"}:
                continue
            with self.subTest(seed=sample["seed"], slot=sample["slot"]):
                proposal = assemble(info, sample)
                if "filtered" not in proposal["design"]:
                    continue
                design = proposal["design"]
                rejected.update(design["filtered"])
                self.assertEqual(sum(design["filtered"].values()) + design["attached"], design["proposed"])
                if design["attached"] < MIN_BODY:
                    self.assertEqual(proposal["rejected"], "INSUFFICIENT_BODY")
                    self.assertNotIn("ldr", proposal)
                    continue
                details = inspect_details(sample["prompt"], proposal["ldr"])
                self.assertTrue(details and all(d["matched"] for d in details), details)
                if info["kind"] == "kart":
                    self.assertEqual(len(next(d["ids"] for d in details if d["key"] == "steering")), 1)
        self.assertLessEqual({"seat_limit", "cargo_space"}, rejected)

    def test_fixed_prefix_is_not_a_completed_neural_design(self):
        from experiments.showcase import PROMPTS
        from generators.hybrid import _attach
        import bricknet as bn

        for text in [KART, SPORT, *PROMPTS.values()]:
            with self.subTest(text=text):
                data = prepare(text, 2)
                parsed = bn.parse_sample(data["prefix"])
                self.assertIsNone(parsed.error)
                self.assertEqual(len(parsed.tree.edges), data["fixed"])
                ldr, placed, skips = _attach(data, parsed.tree)
                for d in inspect_details(text, ldr):
                    self.assertTrue(d["matched"], d["label"])
                self.assertEqual(len(placed), data["fixed"])
                self.assertFalse(skips)
                result = assemble(data, dict(tokens=1, truncated=False, continuation=""))
                self.assertEqual(result["rejected"], "INSUFFICIENT_BODY")
                self.assertEqual(result["design"]["attached"], 0)
                self.assertEqual(result["design"]["proposed"], 0)
                self.assertNotIn("ldr", result)

    def test_sets_colored_roof_and_true_two_seat_layout(self):
        self.assertIn("tile", prepare("A compact blue car with a flat hood and a white roof.", 0)["prefix"])
        self.assertIn("white", prepare("一辆白色车顶的蓝色小车", 2)["prefix"])
        self.assertIn("two-seat", prepare("红色双座卡丁车", 1)["caption"])
        self.assertEqual(prepare(KART, 1)["prefix"].count("minifig seat"), 2)
        self.assertEqual(prepare(KART, 1)["prefix"].count("steering stand"), 1)
        with self.assertRaisesRegex(ValueError, "座"):
            prepare("three-seat kart", 1)
        with self.assertRaisesRegex(ValueError, "不支持"):
            prepare("A go-kart without a steering wheel", 1)

    def test_distinct_adapter_and_selected_from_cli(self):
        from pipeline.cli import parser, _start, _bind
        from pipeline.launcher import arguments

        for mode in ("guided", "hybrid"):
            args = arguments(KART, render="off", generator=mode)
            _, e = _start(parser().parse_args(args))
            identity = e.sampler.identity
            self.assertIn(mode, identity)
            self.assertFalse(e.sampler.supports_prefix)
            _bind(e, None, None)
            self.assertEqual(e.sampler.identity, identity)
        self.assertNotEqual(resolve("guided").identity, resolve("hybrid").identity)
        with self.assertRaisesRegex(ValueError, "回滚"):
            resolve("guided")(KART, "a", 1)

    def test_recorded_prefix_and_model_supplied_parts_are_counted_separately(self):
        from pipeline.cli import parser, _start
        from pipeline.runtime import drive
        from pipeline.dashboard import publish
        from pipeline.files import load
        from generators.builder import Vehicle
        import bricknet as bn

        # Build a deterministic continuation in a test, no actual weight load needed.
        data = prepare(KART, 2)
        v = Vehicle("kart", "red", 2, seats=2)
        complete = v.build().splitlines()
        top = complete[19:]
        tree = bn.sample_tree(bn.parse_ldr("\n".join(top)), method="bfs", seed=0)
        text = bn.serialize_tree(tree)
        self.assertTrue(text.startswith(data["prefix"]))
        cont = text[len(data["prefix"]) :]
        raw = dict(tokens=431, truncated=False, continuation=cont)
        _, engine = _start(
            parser().parse_args(
                ["run", "--generator", "guided", "--prompt", KART, "--no-visual", "--seed", "2"]
            )
        )
        with TemporaryDirectory() as tmp, patch.object(engine.sampler, "sample_body", return_value=raw):
            folder = Path(tmp)
            result = drive(engine, folder)
            self.assertEqual(result["status"], "DELIVERED")
            record = load(folder).result()["generations"][0]
            self.assertEqual(record["body"]["prefix"], data["prefix"])
            self.assertEqual(record["body"]["continuation"], cont)
            self.assertEqual(record["design"]["fixed"], 3)
            self.assertEqual(len(record["body"]["placed"]), record["design"]["attached"])
            self.assertEqual(record["design"]["attached"], len(top) - 4)
            self.assertEqual(record["design"]["proposed"], len(top) - 4)
            self.assertIn("预装", publish(folder).read_text("utf8"))
            self.assertIn("预装", (folder / "README.md").read_text("utf8"))
