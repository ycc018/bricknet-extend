"""Check the double-click launcher against the real integrated CLI."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline import cli, launcher


class Launcher(unittest.TestCase):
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
        self.assertEqual(args.prompt, "A small red car with four black wheels mounted on axles.")
        self.assertEqual((args.initial, args.rollbacks, args.resamples), (2, 1, 1))
        self.assertEqual((args.compare, args.renderer, args.render_device), (True, "renderer", "gpu"))
        self.assertFalse(args.no_visual)

    def test_prompt_is_data_even_with_shell_characters_or_cli_flags(self):
        for text in ['一辆 "红色" 小车 & 4 个轮子 | 100% !', "--count 99 --no-visual"]:
            args = cli.parser().parse_args(launcher.arguments(f"  {text}  "))
            self.assertEqual(args.prompt, text)
            self.assertEqual(args.initial, 2)
            self.assertFalse(args.no_visual)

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
