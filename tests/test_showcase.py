"""Recreate or share selected demonstrations without implicitly invoking a GPU."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class Showcase(unittest.TestCase):
    def test_extended_collection_keeps_all_four_generators_and_correct_sources(self):
        from experiments.showcase import commands
        from pipeline.cli import parser

        specs = commands(Path("out"), neural=True, visual=True, render="gpu", extended=True)
        jobs = {a.out.name: a for a in (parser().parse_args(spec) for spec in specs)}
        self.assertEqual(len(jobs), 10)
        self.assertEqual((jobs["two-seats"].generator, jobs["two-seats"].target), ("builder", 2))
        for key, seed in (("hybrid", 971031), ("guided", 971003)):
            job = jobs[key]
            self.assertEqual((job.generator, job.seed, job.initial, job.resamples), (key, seed, 1, 2))
            self.assertEqual(job.paths, [])
            self.assertTrue(job.mechanical and job.paint)
        with self.assertRaises(ValueError):
            commands(Path("out"), neural=False, visual=True, render=None, extended=True)

    def test_default_builds_are_replays_and_two_real_variants(self):
        from experiments.showcase import commands
        from pipeline.cli import parser

        root = Path("output/example")
        jobs = commands(root, neural=False, visual=False, render=None)
        self.assertEqual(len(jobs), 7)
        for spec in jobs:
            args = parser().parse_args(spec)
            self.assertIsNone(args.renderer)
            self.assertEqual(args.command, "run")
            self.assertTrue(args.no_visual)
            if args.paths:
                self.assertTrue(args.mechanical)
                self.assertTrue(args.paths[0].is_file())
                self.assertIsNone(args.initial)
                self.assertEqual((args.rollbacks, args.resamples), (0, 0))
            else:
                self.assertEqual((args.generator, args.initial, args.seed), ("builder", 2, 7202))
            self.assertEqual(args.out.parent, root)
        self.assertEqual(len({parser().parse_args(spec).out for spec in jobs}), 7)

    def test_neural_run_is_explicit_and_never_replaced_by_fixture(self):
        from experiments.showcase import commands
        from pipeline.cli import parser

        jobs = commands(Path("out"), neural=True, visual=True, render="gpu")
        args = parser().parse_args(jobs[0])
        self.assertEqual((args.generator, args.initial, args.seed), ("bricknet", 1, 823997933))
        self.assertEqual(args.paths, [])
        self.assertEqual(
            (args.renderer, args.render_device, args.mechanical, args.paint), ("renderer", "gpu", True, True)
        )
        self.assertNotIn("blue-tilted.ldr", str(jobs))

    def test_demo_never_overwrites_user_folder(self):
        from experiments.showcase import main

        with TemporaryDirectory() as tmp, patch("pipeline.cli.main") as run:
            self.assertEqual(main(["--out", tmp]), 2)
            run.assert_not_called()
