"""Machine checks must work before the large dependencies are installed."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class Doctor(unittest.TestCase):
    def test_minimal_python_without_site_packages_can_diagnose(self):
        with TemporaryDirectory() as d:
            p = subprocess.run(
                [sys.executable, "-S", "-B", "-m", "pipeline", "doctor", "--data", d, "--json"],
                capture_output=True,
                encoding="utf-8",
                cwd=Path(__file__).resolve().parents[1],
                timeout=40,
                env=dict(__import__("os").environ, PYTHONUTF8="1", PYTHONPATH=""),
            )
            self.assertNotEqual(p.returncode, 0)
            data = json.loads(p.stdout)
            self.assertFalse(data["mechanical"]["ok"])
            self.assertFalse(data["bricknet"]["ok"])
            self.assertIn("pybullet", data["mechanical"]["missing"])

    def test_optional_features_do_not_block_local_build(self):
        from pipeline import doctor

        with TemporaryDirectory() as tmp, patch.object(doctor, "available", return_value=True):
            folder = Path(tmp)
            render = folder / "no-python"
            for name in doctor.builder_parts():
                path = folder / "cvx" / (name + ".cvx.obj")
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"mesh")
            self.assertGreater(len(doctor.builder_parts()), 20)
            data = doctor.check(folder, cuda=False, renderer=render)
            self.assertTrue(data["mechanical"]["ok"])
            self.assertFalse(data["bricknet"]["ok"])
            self.assertFalse(data["preview"]["ok"])
            self.assertFalse(data["appearance"]["ok"])
            self.assertFalse(data["render"]["ok"])
            (folder / "cvx" / "3483.cvx.obj").write_bytes(b"")
            data = doctor.check(folder, cuda=False, renderer=render)
            self.assertIn("3483.cvx.obj", str(data["mechanical"]["missing"]))
            self.assertFalse(data["mechanical"]["ok"])

    def test_cli_help_includes_doctor(self):
        from pipeline.cli import parser

        self.assertEqual(parser().parse_args(["doctor"]).command, "doctor")
