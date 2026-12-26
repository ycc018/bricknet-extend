"""Offline run index, including failures, with no trust in old HTML or JSON paths."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pipeline.controller import Engine, Limits
from pipeline.runtime import drive

MODELS = Path(__file__).parent / "models"


class Gallery(TestCase):
    def test_comparison_is_opt_in_and_must_be_the_published_study(self):
        from zipfile import ZipFile
        from pipeline.cli import main
        from pipeline.portable import package
        from pipeline.gallery import build

        self.run_case(self.root / "example", "two-axles-tyres.ldr")
        study = self.root / "comparison.html"
        study.write_text("unrelated", encoding="utf8")
        self.assertNotIn('href="comparison.html"', build(self.root).read_text("utf8"))
        with self.assertRaises(ValueError):
            package(self.root, self.root / "invalid.zip", include_study=True)
        self.assertFalse((self.root / "invalid.zip").exists())
        self.assertEqual(study.read_text("utf8"), "unrelated")
        template = Path(__file__).resolve().parents[1] / "experiments" / "visuals.html"
        study.write_text(template.read_text("utf8").replace("__VEHICLE_DATA__", "{}"), "utf8")
        with self.assertRaises(ValueError):
            build(self.root, include_study=True)
        import json
        study_json = json.loads(template.with_name("vehicle-visuals.example.json").read_text("utf8"))
        content = json.dumps(dict(**study_json, images={}, files={}))
        study.write_text(template.read_text("utf8").replace("__VEHICLE_DATA__", content), "utf8")
        target = self.root / "report.zip"
        self.assertEqual(main(["gallery", str(self.root), "--zip", str(target), "--include-study"]), 0)
        with ZipFile(target) as z:
            self.assertEqual(z.read("comparison.html"), study.read_bytes())
            self.assertIn(b'href="comparison.html"', z.read("index.html"))
        page = build(self.root)
        self.assertNotIn('href="comparison.html"', page.read_text(encoding="utf8"))

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "已保存的任务"
        self.root.mkdir()

    def run_case(self, folder, source):
        e = Engine("gallery-one", '<b>警车</b> & "hello"', preferences={}, limits=Limits(external_first=True))
        e.add(source, (MODELS / source).read_text(encoding="utf-8"))
        drive(e, folder)

    def test_parts_are_separate_from_acceptance_and_visual_score(self):
        from pipeline.gallery import build

        folder = self.root / "no-spoiler"
        source = "two-axles-tyres.ldr"
        e = Engine("gallery-body", "橙色跑车，带黑色尾翼", preferences={}, limits=Limits(external_first=True))
        e.add(source, (MODELS / source).read_text(encoding="utf-8"))
        drive(e, folder)
        old = (folder / "state.json").read_bytes()
        html = build(self.root).read_text(encoding="utf8")
        self.assertIn("尾翼待确认", html)
        self.assertIn("13/13", html)
        self.assertIn("已交付", html)
        self.assertEqual((folder / "state.json").read_bytes(), old)

    def test_builds_missing_reports_and_lists_both_outcomes_without_rescoring(self):
        from pipeline.gallery import build
        from pipeline.cli import main

        a = self.root / "a #01"
        b = self.root / "b"
        self.run_case(a, "two-axles-tyres.ldr")
        self.run_case(b, "pin-kart.ldr")
        saved = (a / "state.json").read_bytes()
        self.assertEqual(main(["gallery", str(self.root)]), 0)
        index = self.root / "index.html"
        html = index.read_text(encoding="utf8")
        self.assertNotIn("<b>警车", html)
        self.assertIn("&lt;b&gt;", html)
        self.assertIn('href="a%20%2301/index.html"', html)
        self.assertIn('href="b/index.html"', html)
        self.assertIn("13/13", html)
        self.assertIn("12/13", html)
        self.assertIn("未交付", html)
        self.assertTrue((a / "index.html").exists())
        self.assertTrue((b / "index.html").exists())
        self.assertNotIn("https://", html)
        self.assertEqual(build(self.root), index.resolve())
        self.assertEqual((a / "state.json").read_bytes(), saved)
        self.assertEqual(index.read_text(encoding="utf8"), html)
        # A task with an existing report must never be treated as an index.
        with self.assertRaises(ValueError):
            build(a)
        (a / "accepted/C01-v1.ldr").write_text("0 changed")
        with self.assertRaises(ValueError):
            build(self.root)

    def test_unrelated_files_are_never_overwritten(self):
        from pipeline.gallery import build

        with self.assertRaises(ValueError):
            build(self.root)
        self.run_case(self.root / "a", "two-axles-tyres.ldr")
        page = self.root / "index.html"
        page.write_text("mine")
        with self.assertRaises(ValueError):
            build(self.root)
        self.assertEqual(page.read_text(), "mine")

    def test_portable_zip_is_bounded_to_known_task_outputs_and_refuses_overwrite(self):
        from zipfile import ZipFile
        from pipeline.cli import main
        from pipeline.portable import package

        a = self.root / "蓝车 #1"
        self.run_case(a, "two-axles-tyres.ldr")
        unrelated = [
            self.root / "personal.pdf",
            a / "token.txt",
            a / "accepted" / "random.txt",
            a / "reports" / "other.json",
            a / "report.html",
            a / "C01/v1" / "personal.png",
        ]
        for path in unrelated:
            path.write_text("private")
        target = self.root / "展示.zip"
        self.assertEqual(main(["gallery", str(self.root), "--zip", str(target)]), 0)
        with ZipFile(target) as z:
            self.assertIsNone(z.testzip())
            names = set(z.namelist())
            self.assertIn("index.html", names)
            self.assertIn("蓝车 #1/index.html", names)
            self.assertIn("蓝车 #1/accepted/C01-v1.glb", names)
            self.assertIn("蓝车 #1/accepted/C01-v1-parts.csv", names)
            self.assertFalse({f.relative_to(self.root).as_posix() for f in unrelated} & names)
            self.assertNotIn("蓝车 #1/.display.lock", names)
            self.assertNotIn("蓝车 #1/state.json", names)
        with self.assertRaises(ValueError):
            package(self.root, target)
        with self.assertRaises(ValueError):
            package(self.root, self.root / "notes.md")
        self.assertFalse((self.root / "notes.md").exists())
