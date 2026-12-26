"""The same public port must work for initial generation, retries and rollback."""

import io
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline.controller import Engine, Limits
from pipeline.files import load

MODELS = Path(__file__).resolve().parent / "models"
GOOD = (MODELS / "two-axles-tyres.ldr").read_text(encoding="utf-8")
BAD = (MODELS / "two-axles.ldr").read_text(encoding="utf-8")
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")


class Samples:
    identity = "two-samples/1"
    supports_prefix = False

    def __init__(self, *items):
        self.items = iter(items)
        self.calls = []

    def __call__(self, prompt, prefix, seed):
        self.calls.append((prompt, prefix, seed))
        return next(self.items)


def draw(ldr):
    return dict(ldr=ldr, truncated=False, tokens=0)


class Adapter(unittest.TestCase):
    def test_decode_disjoint_formats_and_no_prefix_bypass(self):
        from decision.generation import decode

        self.assertEqual(decode(draw(GOOD)), {"text": None, "ldr": GOOD})
        for obj in (
            None,
            1,
            {},
            draw("  "),
            dict(draw(GOOD), continuation=""),
            dict(draw(GOOD), tokens=True),
            dict(draw(GOOD), truncated="yes"),
            dict(continuation=KART, truncated=False, tokens=0),
        ):
            with self.subTest(obj=type(obj)), self.assertRaises(ValueError):
                decode(obj)
        with self.assertRaises(ValueError):
            decode(draw(GOOD), KART, 5)

    def test_factory_and_lazy_runtime(self):
        from generators import resolve
        from generators.bricknet import BrickNetSampler

        self.assertIsInstance(resolve("bricknet"), BrickNetSampler)
        plugin = resolve("generators.chassis:create")
        self.assertFalse(plugin.supports_prefix)
        self.assertIn("1 1 0 0 0 ", plugin("A blue car", "", 1)["ldr"])
        self.assertIn("1 4 0 0 0 ", plugin("红色小车", "", 1)["ldr"])
        for name in ("no_colon", ":empty", "generators.chassis:nope", "generators.chassis:"):
            with self.assertRaises(ValueError):
                resolve(name)

    def test_all_initial_candidates_checked_before_repair_or_resample(self):
        from pipeline.runtime import drive

        g = Samples(dict(continuation=KART, truncated=False, tokens=358), draw(GOOD))
        e = Engine(
            "batch",
            "A kart",
            limits=Limits(initial=2, resamples=1, external_first=True),
            sampler=g,
            preferences={},
        )
        with TemporaryDirectory() as root:
            result = drive(e, Path(root))
            restored = load(Path(root))
            self.assertEqual(restored.run()["accepted"], result["accepted"])
        self.assertEqual(g.calls, [("A kart", "", 7201), ("A kart", "", 7202)])
        self.assertEqual(result["used"]["initial"], 2)
        self.assertEqual(result["used"]["tokens"], 358)
        self.assertEqual(result["accepted"][0]["candidate_id"], "C02")
        self.assertEqual(result["used"]["checks"], 2)
        self.assertEqual(result["searches"], [])
        self.assertEqual([x["action"] for x in result["generations"]], ["GENERATE", "GENERATE"])

    def test_retry_from_same_adapter_and_no_silent_acceptance_of_ldr(self):
        from pipeline.runtime import drive

        g = Samples(draw(BAD), draw(GOOD))
        e = Engine(
            "retry",
            "car",
            limits=Limits(initial=1, resamples=1, external_first=True),
            sampler=g,
            preferences={},
        )
        with TemporaryDirectory() as root:
            result = drive(e, Path(root))
        self.assertEqual([x["action"] for x in result["generations"]], ["GENERATE", "RESAMPLE"])
        self.assertEqual([x["outcome"] for x in result["candidates"]], ["FAILED", "ELIGIBLE"])
        self.assertEqual(g.calls, [("car", "", 7201), ("car", "", 7202)])
        self.assertEqual(len(result["accepted"]), 1)

    def test_partial_generation_truncation_and_budget(self):
        g = Samples(dict(continuation=KART, truncated=True, tokens=640))
        e = Engine("cap", "car", limits=Limits(initial=2, tokens=640), sampler=g, preferences={})
        r = e.run()
        self.assertEqual(r["reason"], "TOKEN_BUDGET")
        self.assertEqual(r["generations"][0]["error"], "NO_EOS")
        self.assertEqual(r["used"]["initial"], 1)
        self.assertFalse(r["candidates"])
        self.assertEqual(
            Engine("bad", "car", limits=Limits(initial=1), sampler=Samples(None)).run()["reason"],
            "GENERATOR_UNAVAILABLE",
        )

    def test_whole_generation_uses_its_own_token_ceiling(self):
        from generators import resolve
        from pipeline.cli import _start, parser

        g = Samples(dict(continuation=KART, truncated=False, tokens=1050))
        g.full_cap = 4096
        self.assertEqual(resolve("bricknet").full_cap, 4096)
        _, cli = _start(
            parser().parse_args(
                ["run", "--prompt", "car", "--count", "2", "--rollbacks", "1", "--resamples", "1"]
            )
        )
        self.assertGreaterEqual(cli.limits.tokens, 4096 * 3 + 640)
        self.assertEqual(Limits(initial=2, resamples=1, rollbacks=1).tokens, cli.limits.tokens)
        e = Engine(
            "whole",
            "car",
            limits=Limits(initial=1, external_first=True),
            sampler=g,
            preferences={},
        )
        r = e.run()
        self.assertEqual(r["status"], "WAITING")
        self.assertEqual(r["used"]["tokens"], 1050)
        self.assertEqual(r["generations"][0]["cap"], 4096)
        self.assertEqual(e.pool.current("C01")["sequence"].strip(), KART.strip())
        g = Samples(dict(continuation=KART, truncated=False, tokens=1050))
        g.full_cap = 4096
        e = Engine("tiny", "car", limits=Limits(initial=1, tokens=4095), sampler=g)
        self.assertEqual(e.run()["reason"], "TOKEN_BUDGET")
        self.assertFalse(g.calls)

    def test_template_requires_no_language_tokens(self):
        from generators import resolve

        g = resolve("generators.chassis:create")
        e = Engine(
            "direct",
            "car",
            limits=Limits(initial=1, tokens=0, external_first=True),
            sampler=g,
            preferences={},
        )
        self.assertEqual(e.run()["status"], "WAITING")
        self.assertEqual(e.used["tokens"], 0)

    def test_adapter_caps_entire_vehicle_and_suffix_separately(self):
        from generators import resolve

        sampler = resolve("bricknet")
        sampler.network = (object(), object())
        with patch("generators.bricknet._draw", return_value=[{}]) as sample:
            sampler("  A car  ", "", 42)
            self.assertEqual(sample.call_args.kwargs["cap"], 4096)
            self.assertEqual(sample.call_args.args[2][0]["base"], "A car\n")
            sampler("A car", "a plate 2x2 | black\n", 43)
            self.assertEqual(sample.call_args.kwargs["cap"], 640)
            self.assertEqual(sample.call_args.args[2][0]["base"], "A car\na plate 2x2 | black\n")

    def test_failed_initial_is_reported_clearly(self):
        from pipeline.runtime import drive

        g = Samples(dict(continuation=KART, truncated=True, tokens=640))
        e = Engine("truncated", "car", limits=Limits(initial=1), sampler=g, preferences={})
        with TemporaryDirectory() as out:
            r = drive(e, Path(out))
            self.assertEqual(r["reason"], "NO_VALID_CANDIDATE")
            self.assertIn("NO_EOS", (Path(out) / "README.md").read_text(encoding="utf-8"))
            self.assertIn("预计 token | 实际 token", (Path(out) / "README.md").read_text(encoding="utf-8"))

    def test_generated_prefix_uses_the_same_adapter_and_full_report_on_progress(self):
        from test_decision_engine import partially_repaired

        from decision.mechanical_probes import _decode, retyre
        from pipeline.runtime import drive

        s = partially_repaired()
        fixed = _decode(retyre(s.tree, {12: "50951", 14: "50951"}))[0]
        prefix = "".join(s.text.splitlines(keepends=True)[:23])
        g = Samples(
            dict(continuation=s.text, truncated=False, tokens=432),
            dict(continuation=fixed[len(prefix) :], truncated=False, tokens=110),
        )
        g.supports_prefix = True
        e = Engine(
            "genprefix",
            "car",
            limits=Limits(initial=1, rollbacks=1, trials=0, external_first=True),
            sampler=g,
            preferences={},
        )
        with TemporaryDirectory() as out:
            r = drive(e, Path(out))
        self.assertEqual(g.calls, [("car", "", 7201), ("car", prefix, 7202)])
        self.assertEqual([g["action"] for g in r["generations"]], ["GENERATE", "ROLLBACK"])
        self.assertTrue(r["generations"][1]["progress"])
        self.assertEqual(r["used"]["tokens"], 542)
        self.assertIn("straight_roll", r["candidates"][0]["failed"])
        self.assertFalse(r["accepted"])

    def test_malformed_assembly_does_not_disable_next_candidate(self):
        g = Samples(dict(continuation=KART, truncated=False, tokens=290), draw(GOOD))
        e = Engine("broken", "car", limits=Limits(initial=2, external_first=True), sampler=g, preferences={})
        with patch("decision.generation._decode", side_effect=ValueError("broken assembly")):
            r = e.run()
        self.assertEqual(r["status"], "WAITING")
        self.assertEqual(r["used"]["tokens"], 290)
        self.assertIsNone(r["generator_error"])
        self.assertEqual(r["generations"][0]["error"], "INVALID_SEQUENCE")
        self.assertEqual(len(r["requests"]), 1)

    def test_restart_partial_first_batch_without_repeating_an_expensive_draw(self):
        from pipeline.runtime import drive

        class Interrupted(Samples):
            def __call__(self, prompt, prefix, seed):
                if seed == 7202:
                    raise KeyboardInterrupt
                return super().__call__(prompt, prefix, seed)

        e = Engine(
            "save",
            "car",
            limits=Limits(initial=2, external_first=True),
            sampler=Interrupted(draw(BAD)),
            preferences={},
        )
        with TemporaryDirectory() as out:
            with self.assertRaises(KeyboardInterrupt):
                drive(e, Path(out))
            g = Samples(draw(GOOD))
            saved = load(Path(out), sampler=g)
            self.assertEqual(saved.used["initial"], 1)
            r = drive(saved, Path(out))
        self.assertEqual(g.calls, [("car", "", 7202)])
        self.assertEqual(r["accepted"][0]["candidate_id"], "C02")
        self.assertEqual(r["used"]["initial"], 2)

    def test_unsupported_prefix_can_still_resample(self):
        g = Samples(dict(continuation=KART, truncated=False, tokens=310), draw(GOOD))
        e = Engine(
            "whole",
            "A kart",
            limits=Limits(initial=1, trials=0, rollbacks=1, resamples=1),
            sampler=g,
            preferences={},
        )
        r = e.run()
        self.assertEqual(r["used"]["rollbacks"], 0)
        self.assertEqual(r["used"]["resamples"], 1)
        self.assertEqual(r["status"], "WAITING")


class CLI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "项目联调"

    def cli(self, *argv, success=True):
        from pipeline.__main__ import main

        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            ret = main(list(map(str, argv)))
        self.assertEqual(ret, 0 if success else 2, out.getvalue())
        return out.getvalue()

    def test_custom_generator_never_imports_default_adapter(self):
        # Use an isolated interpreter so previously imported test modules cannot hide a dependency.
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys\nsys.modules['generators.bricknet'] = None\n"
                "from pipeline.cli import main\nraise SystemExit(main())",
                "run",
                "--generator",
                "generators.chassis:create",
                "--no-visual",
                "--prompt",
                "blue car",
                "--out",
                str(self.out),
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=100,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.out / "accepted/C01-v1.ldr").is_file())

    def test_prompt_to_ldr_resume_and_explicit_plugin(self):
        self.cli(
            "run",
            "--prompt",
            "A blue car",
            "--generator",
            "generators.chassis:create",
            "--out",
            self.out,
            "--no-visual",
            "--count",
            "2",
        )
        e = load(self.out)
        r = e.result()
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual(r["preferences"], {})
        self.assertEqual(len(r["candidates"]), 1)
        self.assertEqual(r["generations"][1]["error"], "DUPLICATE")
        self.assertEqual(r["used"]["initial"], 2)
        self.assertIn("1 1 0 0 0 ", (self.out / "accepted/C01-v1.ldr").read_text(encoding="utf-8"))
        with patch("generators.import_module", side_effect=AssertionError("snapshot must not load a plugin")):
            self.cli("resume", self.out)
        self.assertEqual(load(self.out).result()["generations"], r["generations"])

    def test_replay_without_any_generator(self):
        self.cli("run", MODELS / "two-axles-tyres.ldr", "--out", self.out)
        r = load(self.out).result()
        self.assertEqual(r["preferences"], {})
        self.assertEqual(r["generations"], [])
        self.assertEqual(r["status"], "DELIVERED")

    def test_ambiguous_inputs_and_unsupported_rollback_rejected(self):
        for options in (
            [],
            ["--count", "0"],
            ["--prompt", "A car", "--count", "-1"],
            [MODELS / "two-axles.ldr", "--count", "1"],
            ["--prompt", "A car", "--no-visual", "--body-color", "blue"],
            ["--prompt", "A car", "--generator", "generators.chassis:create", "--rollbacks", "1"],
        ):
            with self.subTest(options=options):
                self.cli("run", *options, "--out", self.out, success=False)
                self.assertFalse(self.out.exists())

    def test_native_preferences_use_actual_description(self):
        from pipeline.cli import _start, parser

        for prompt, color in (
            ("A small blue go-kart with black tires", "blue"),
            ("一辆红色小车", "red"),
            ("A small green off-road car with four large tyres.", "green"),
            ("Car with red wheels", None),
            ("Green and yellow car", None),
        ):
            opts = parser().parse_args(
                ["run", "--prompt", prompt, "--generator", "generators.chassis:create"]
            )
            _, engine = _start(opts)
            prefs = engine.pool.state["preferences"]
            self.assertEqual(prefs.get("body_color", {}).get("value"), color)
            self.assertEqual(prefs["appearance"]["min_score"], 0.5)

    def test_resume_requires_explicit_same_plugin_for_more_draws(self):
        from pipeline.cli import _start, parser
        from pipeline.files import save

        args = [
            "run",
            "--prompt",
            "A car",
            "--generator",
            "generators.chassis:create",
            "--resamples",
            "1",
            "--no-visual",
            "--out",
            str(self.out),
        ]
        _, e = _start(parser().parse_args(args))
        self.assertEqual(e.run()["status"], "WAITING")
        save(self.out, e)
        with patch(
            "generators.import_module", side_effect=AssertionError("do not import an untrusted plugin")
        ):
            self.cli("resume", self.out, success=False)
        self.cli("resume", self.out, "--generator", "bricknet", success=False)
        self.cli("resume", self.out, "--generator", "generators.chassis:create")
        self.assertEqual(load(self.out).result()["status"], "DELIVERED")
