"""Check the double-click launcher against the real integrated CLI."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline import cli, launcher


class Launcher(unittest.TestCase):
    def test_optional_visual_caption_keeps_the_actual_input_and_constraints(self):
        text = "一辆蓝色轿车，带白色车顶。"
        caption = "A blue car with a white roof."
        args = launcher.arguments(text, generator="builder", render="off", visual_prompt=caption)
        _, engine = cli._start(cli.parser().parse_args(args))
        req = engine.run()["requests"][0]
        self.assertEqual(req["prompt"], text)
        self.assertEqual(req["preferred"]["body_color"]["value"], "blue")
        self.assertEqual(req["preferred"]["appearance"], dict(description=caption, min_score=0.5))
        self.assertEqual(engine.pool.state["prompt"], text)
        for opt in ("", "  ", text):
            argv = launcher.arguments(text, generator="builder", render="off", visual_prompt=opt)
            self.assertIsNone(cli.parser().parse_args(argv).visual_prompt)
        argv = launcher.arguments(text, generator="builder", visual=False, visual_prompt=caption)
        self.assertIsNone(cli.parser().parse_args(argv).visual_prompt)
        for extra in (["--no-visual", "--visual-prompt", caption], ["--visual-prompt", "   "]):
            with self.assertRaises(ValueError):
                cli._start(cli.parser().parse_args(["run", "--generator", "builder", "--prompt", text, *extra]))

    def test_only_an_exact_example_can_suggest_a_translated_visual_description(self):
        for kind, (zh, en) in launcher.EXAMPLES.items():
            caption = launcher.example_caption(zh)
            self.assertTrue(caption and caption.isascii())
            self.assertEqual(launcher.example_caption(en), "")
            self.assertEqual(launcher.example_caption(zh + "带一面旗子"), "")
            if kind == "轿车":
                self.assertIn("white roof", caption)
                self.assertNotIn("hood", caption)
        self.assertEqual(launcher.example_caption("一辆白色的皮卡"), "")

    def test_all_prompt_presets_are_editable_text_and_select_the_intended_vehicle(self):
        from generators.builder import describe
        from requirements_parser.details import seat_count

        self.assertEqual(len(launcher.EXAMPLES), 5)
        for key, (zh, en) in launcher.EXAMPLES.items():
            self.assertEqual(describe(zh), describe(en), key)
            self.assertEqual(seat_count(zh), seat_count(en))
            for mode in launcher.MODES.values():
                text = launcher.prompt_example(key, mode)
                self.assertEqual(text, en if mode == "bricknet" else zh)
                args = cli.parser().parse_args(launcher.arguments(text, generator=mode, render="off"))
                self.assertEqual((args.prompt, args.generator, args.paths), (text, mode, []))

    def test_import_requires_files_and_explicitly_selects_verification_options(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / "中文 & 100%.ldr"
            model.write_text("0 test")
            args = launcher.import_arguments(
                [model],
                prompt="一辆红色跑车",
                mechanical=True,
                paint=True,
                compare=True,
                visual=True,
                render="off",
            )
            parsed = cli.parser().parse_args(args)
            self.assertEqual(parsed.paths, [model])
            self.assertEqual(parsed.prompt, "一辆红色跑车")
            self.assertTrue(parsed.mechanical and parsed.paint and parsed.compare)
            self.assertIsNone(parsed.initial)
            parsed = cli.parser().parse_args(
                launcher.import_arguments(
                    [model],
                    prompt="",
                    mechanical=False,
                    paint=True,
                    compare=False,
                    visual=False,
                    render="cpu",
                )
            )
            self.assertTrue(parsed.no_visual)
            self.assertFalse(parsed.paint or parsed.mechanical or parsed.compare)
            self.assertIsNone(parsed.prompt)
            self.assertEqual(parsed.render_device, "cpu")
            for files in ([], [root / "missing.ldr"], [model, model]):
                with self.assertRaises(ValueError):
                    launcher.import_arguments(files, prompt="", render="off")

    def test_renderer_is_separate_from_visual_checks(self):
        args = cli.parser().parse_args(
            launcher.arguments("一辆蓝色轿车", generator="builder", render="cpu", visual=False, paint=True)
        )
        self.assertEqual(args.renderer, "renderer")
        self.assertTrue(args.no_visual)
        self.assertFalse(args.paint)

    def test_builder_mode_is_distinct_and_never_uses_prefix_sampling(self):
        args = cli.parser().parse_args(
            launcher.arguments("一辆蓝色的皮卡", generator="builder", render="off", seed="2", count="2")
        )
        self.assertEqual(args.generator, "builder")
        self.assertEqual((args.initial, args.resamples, args.rollbacks), (2, 0, 0))
        self.assertIsNone(args.renderer)
        self.assertTrue(args.mechanical)
        self.assertTrue(args.paint)
        args = cli.parser().parse_args(
            launcher.arguments("A red car", generator="bricknet", mechanical=False, paint=False)
        )
        self.assertFalse(args.mechanical)
        self.assertFalse(args.paint)
        self.assertEqual(args.generator, "bricknet")
        with self.assertRaises(ValueError):
            launcher.arguments("A red car", generator="builder", count="3")
        with self.assertRaises(ValueError):
            launcher.arguments("A red car", generator="untrusted:plugin")
        with self.assertRaises(ValueError):
            launcher.arguments("An airplane", generator="builder")

    def test_windows_entry_loads_project_environment_then_launches_form(self):
        entry = Path(__file__).parents[1] / "启动小车生成.cmd"
        lines = entry.read_text(encoding="ascii").splitlines()
        self.assertIn('pushd "%~dp0" || exit /b 1', lines)
        self.assertLess(
            lines.index('call "%~dp0run-env.cmd" || exit /b 1'),
            lines.index('"%PY%" -B -u -m pipeline.launcher'),
        )

    def test_defaults_generate_from_text_without_replay(self):
        args = cli.parser().parse_args(launcher.arguments(launcher.EXAMPLE))
        self.assertEqual(args.command, "run")
        self.assertFalse(args.paths)
        for part in ("hood", "windshield", "cab", "four", "wheels", "axles"):
            self.assertIn(part, args.prompt)
        self.assertEqual((args.initial, args.rollbacks, args.resamples), (1, 0, 5))
        self.assertEqual((args.compare, args.renderer, args.render_device), (True, "renderer", "gpu"))
        self.assertFalse(args.no_visual)

    def test_prompt_is_data_even_with_shell_characters_or_cli_flags(self):
        for text in ['一辆 "红色" 小车 & 4 个轮子 | 100% !', "--count 99 --no-visual"]:
            args = cli.parser().parse_args(launcher.arguments(f"  {text}  "))
            self.assertEqual(args.prompt, text)
            self.assertEqual(args.initial, 1)
            self.assertFalse(args.no_visual)

    def test_explicit_samples_are_file_replays_with_correct_prompt_and_no_sampler(self):
        from pipeline.summary import markdown

        for key, parts, phrase in [("car", 44, "windshield"), ("flat", 21, "flat rectangular")]:
            with self.subTest(sample=key):
                args = cli.parser().parse_args(launcher.sample_arguments(key, render="off"))
                self.assertIsNone(args.renderer)
                self.assertFalse(args.no_visual)
                self.assertIn(phrase, args.prompt)
                with patch.object(cli, "resolve", side_effect=AssertionError("no generator for replays")):
                    _, engine = cli._start(args)
                self.assertEqual(len(engine.pool.current("C01")["ldr"].splitlines()), parts)
                self.assertEqual(
                    (engine.limits.initial, engine.limits.rollbacks, engine.limits.resamples), (0, 0, 0)
                )
                page = markdown(engine.run())
                self.assertIn("文件复验", page)
                self.assertIn(args.paths[0].name, page)
                self.assertNotIn("BrickNet 自由生成", page)
        args = cli.parser().parse_args(launcher.sample_arguments("car", render="cpu"))
        self.assertEqual((args.renderer, args.render_device), ("renderer", "cpu"))
        with self.assertRaises(ValueError):
            launcher.sample_arguments("other", render="off")

    def test_fresh_seed_by_default_and_optional_replay(self):
        with patch("secrets.randbelow", side_effect=[8201, 9001]) as draw:

            def seed(**kwargs):
                return cli.parser().parse_args(launcher.arguments("car", **kwargs)).seed

            self.assertEqual([seed(), seed(seed="  ")], [8201, 9001])
            self.assertEqual([seed(seed="7208"), seed(seed="0")], [7208, 0])
            self.assertEqual(draw.call_count, 2)
        for invalid in ("3.2", "-1", "abc", str(2**63)):
            with self.assertRaisesRegex(ValueError, "种子"):
                seed(seed=invalid)
        self.assertEqual(cli.parser().parse_args(["run", "--prompt", "car"]).seed, 7201)

    def test_refit_uses_only_the_selected_source_and_the_render_setting(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            source = root / "原车 有空格 & 100%"
            source.mkdir()
            with self.assertRaisesRegex(ValueError, "state.json"):
                launcher.refit_arguments(source, render="off")
            (source / "state.json").write_text("{}", encoding="utf8")
            args = launcher.refit_arguments(source, render="cpu")
            parsed = cli.parser().parse_args(args)
            self.assertEqual((parsed.command, parsed.folder, parsed.render_device), ("refit", source, "cpu"))
            self.assertEqual(parsed.renderer, "renderer")
            self.assertIsNone(
                cli.parser().parse_args(launcher.refit_arguments(source, render="off")).renderer
            )
            with (
                patch.object(launcher, "ask", return_value=args),
                patch.object(cli, "main", return_value=0) as run,
            ):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(launcher.main(root), 0)
                call = cli.parser().parse_args(run.call_args.args[0])
                self.assertEqual(call.out.parent, root)
                self.assertNotEqual(call.out, source)

    def test_optional_controls_and_invalid_entries(self):
        args = cli.parser().parse_args(
            launcher.arguments("卡丁车", count="4", rollbacks="0", resamples="0", compare=False, render="off")
        )
        self.assertEqual((args.initial, args.rollbacks, args.resamples), (4, 0, 0))
        self.assertFalse(args.compare)
        self.assertIsNone(args.renderer)
        cpu = cli.parser().parse_args(launcher.arguments("car", render="cpu"))
        self.assertEqual((cpu.renderer, cpu.render_device), ("renderer", "cpu"))
        for option in (dict(count="0"), dict(rollbacks="-1"), dict(resamples="1.5"), dict(count="")):
            with self.subTest(option=option), self.assertRaises(ValueError):
                launcher.arguments("car", **option)
        with self.assertRaises(ValueError):
            launcher.arguments("  \n ")

    def test_numbers_obey_the_spinbox_limits_even_when_pasted(self):
        with self.assertRaisesRegex(ValueError, "999"):
            launcher.arguments("car", count="1000")

    def test_prefers_review_page_with_folder_fallback(self):
        with TemporaryDirectory() as td, patch.object(launcher.os, "startfile", create=True) as start:
            root = Path(td).resolve()
            launcher.open_folder(root)
            start.assert_called_once_with(root)
            (root / "index.html").touch()
            launcher.open_folder(root)
            start.assert_called_with(root / "index.html")

    def test_opens_only_this_run_and_handles_cancel(self):
        with (
            TemporaryDirectory() as td,
            patch.object(launcher, "ask") as ask,
            patch.object(launcher, "open_folder") as opened,
            patch.object(cli, "main") as pipeline,
            redirect_stdout(io.StringIO()),
        ):
            ask.return_value = None
            self.assertEqual(launcher.main(), 0)
            pipeline.assert_not_called()
            opened.assert_not_called()

            def run(args):
                directory = cli.parser().parse_args(args).out
                directory.mkdir(parents=True, exist_ok=False)
                (directory / "README.md").write_text("本轮没有合格车", encoding="utf-8")
                return 0

            ask.return_value = launcher.arguments("一辆红色小车")
            pipeline.side_effect = run
            for _ in range(2):
                self.assertEqual(launcher.main(Path(td)), 0)
            folders = [call.args[0] for call in opened.call_args_list]
            self.assertEqual(len(set(folders)), 2)
            self.assertTrue(all(p.parent == Path(td) and (p / "README.md").is_file() for p in folders))
            pipeline.side_effect = None
            pipeline.return_value = 2
            self.assertEqual(launcher.main(Path(td)), 2)
            self.assertEqual(opened.call_count, 2)
