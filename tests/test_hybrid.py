"""Neural upper body plus verified chassis, with no fallback to rule-only cars."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from generators import resolve

PROMPT = "A small red car with a front hood, a clear windshield, a cab and a roof. It has four black wheels on two parallel axles."
BODY = """b plate 2x4 | red
a stud stud s hole e 270
c plate 2x4 | red
b stud stud c hole c 0
d brick 1x2 | trans clear
c stud stud f hole a 0
e brick 1x2 | trans clear
c stud stud b hole a 0
f brick 1x4 | trans clear
c stud stud c hole b 0
g plate 2x4 | red
f stud stud c hole e 0
h plate 2x2 | red
g stud stud e hole c 0
i plate 2x4 | red
h stud stud b hole c 0
"""


def received(text=BODY, tokens=150, truncated=False):
    return dict(tokens=tokens, continuation=text, truncated=truncated)


class Hybrid(unittest.TestCase):
    def test_new_mode_is_lazy_and_independent_of_free_generation(self):
        from generators import history_parameters
        from generators.hybrid import prepare

        sampler = resolve("hybrid")
        self.assertIsNone(sampler.network)
        self.assertFalse(sampler.supports_prefix)
        self.assertIsNone(history_parameters(sampler.identity))
        self.assertNotEqual(resolve("bricknet").identity, sampler.identity)
        with self.assertRaises(ValueError):
            sampler(PROMPT, "a plate", 7)
        self.assertEqual(prepare(PROMPT, 2)["prefix"], "a plate 4x8 | red\n")
        self.assertEqual(prepare("A red two-seat go-kart with a steering wheel.", 4)["color"], "red")
        self.assertIn("an orange plate", prepare("A tiny orange car", 4)["caption"])
        self.assertIn(
            "a white roof", prepare("A small blue car with a white roof and four wheels", 4)["caption"]
        )
        self.assertNotIn(
            "four wheels", prepare("A small blue car with a white roof and four wheels", 4)["caption"]
        )
        self.assertIn("small green car", prepare("A small red car", 4, "green")["caption"])
        for prompt, part, color in [
            ("一辆黄色皮卡", "4x10", "yellow"),
            ("一辆白色警车", "4x8", "white"),
            ("蓝色小汽车", "4x8", "blue"),
            ("橙色跑车", "4x10", "orange"),
            ("A green go-kart", "4x8", "green"),
        ]:
            data = prepare(prompt, 3)
            self.assertEqual(data["prefix"], f"a plate {part} | {color}\n")
            self.assertTrue(data["caption"].isascii())
            self.assertIn(color, data["caption"])
        with self.assertRaises(ValueError):
            prepare("a six-wheel truck", 0)

    def test_generated_upper_body_is_checked_and_logged(self):
        from generators.hybrid import prepare, assemble
        from verifier import verify
        from decision.generation import decode

        data = prepare(PROMPT, 2)
        result = assemble(data, received())
        self.assertEqual(result["tokens"], 150)
        self.assertEqual(result["design"]["proposed"], 8)
        self.assertEqual(result["design"]["attached"], 8)
        self.assertEqual(result["design"]["filtered"], {})
        ldr = decode(result, cap=1536)["ldr"]
        self.assertEqual(len(ldr.splitlines()), 28)
        self.assertEqual(ldr.count("3483.dat"), 4)
        self.assertNotIn("30414.dat", ldr)
        self.assertEqual(verify(ldr, required_wheels=4, roll=True)["status"], "PASS")
        self.assertEqual(assemble(data, received())["ldr"], ldr)

    def test_colliding_subtrees_are_excluded_without_moving_bricks(self):
        from generators.hybrid import prepare, assemble

        data = prepare(PROMPT, 2)
        conflict = "j plate 2x4 | red\na stud stud s hole e 270\nk plate 2x4 | red\nj stud stud c hole c 0\n"
        result = assemble(data, received(BODY + conflict))
        self.assertEqual(result["ldr"], assemble(data, received())["ldr"])
        self.assertEqual(result["design"]["filtered"], {"collision": 1, "orphan": 1})
        self.assertEqual(result["design"]["proposed"], 10)

    def test_rejection_is_charged_and_never_yields_a_bare_chassis(self):
        from generators.hybrid import prepare, assemble
        from decision.generation import decode

        for sample, status in [
            (received("", 1), "INSUFFICIENT_BODY"),
            (received("b plate 2x4 | red\na stud stud s hole e 270\n", 20), "INSUFFICIENT_BODY"),
            (received("b invalid | red\n", 7), "INVALID_SEQUENCE"),
            (received(BODY, 1536, True), "NO_EOS"),
        ]:
            raw = assemble(prepare(PROMPT, 3), sample)
            self.assertNotIn("ldr", raw)
            self.assertEqual(decode(raw, cap=1536)["error"], status)
            self.assertEqual(raw["tokens"], sample["tokens"])
            with self.assertRaises(ValueError):
                decode(dict(raw, ldr="unexpected"), cap=1536)
        with self.assertRaises(ValueError):
            decode(dict(tokens=12, rejected="UNTRUSTED", truncated=False))
        with self.assertRaises(ValueError):
            decode(dict(tokens=0, rejected="INSUFFICIENT_BODY", truncated=False))

    def test_pipeline_retries_and_preserves_model_provenance(self):
        from pipeline.cli import parser, _start
        from pipeline.files import load
        from pipeline.runtime import drive
        from pipeline.dashboard import publish
        from pipeline.gallery import build
        from pipeline.launcher import arguments

        opts = arguments(
            PROMPT,
            generator="hybrid",
            count="1",
            seed="42",
            resamples="1",
            rollbacks="3",
            render="off",
            visual=False,
        )
        self.assertEqual(opts[opts.index("--rollbacks") + 1], "0")
        _, engine = _start(parser().parse_args(opts))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "example"
            with patch.object(engine.sampler, "sample_body", side_effect=[received("", 1), received()]):
                result = drive(engine, folder)
            self.assertEqual(result["used"]["tokens"], 151)
            self.assertEqual(result["used"]["resamples"], 1)
            self.assertEqual(result["generations"][0]["error"], "INSUFFICIENT_BODY")
            self.assertEqual(result["status"], "DELIVERED")
            self.assertEqual(result["used"]["checks"], 1)
            self.assertEqual(result["generations"][1]["design"]["attached"], 8)
            self.assertEqual(load(folder).result()["generations"][1]["body"]["continuation"], BODY)
            publish(folder)
            self.assertIn("混合生成", (folder / "index.html").read_text("utf8"))
            self.assertIn("混合生成", build(Path(tmp)).read_text("utf8"))
            self.assertIn("混合生成", (folder / "README.md").read_text("utf8"))
