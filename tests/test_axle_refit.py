"""Exercise the optional conversion using small synthetic wheel-module records."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from decision.contract import read
from pipeline.cli import main, parser
from pipeline.controller import Engine, Limits
from pipeline.files import load, save
from test_review_candidates import clip_report
from test_display import report


def source(folder, *, wide=False, plate=None, fault=None, layout=None, offset=0, **limits):
    e = Engine(
        "source",
        "A car",
        preferences={"appearance": {"min_score": 0.51}},
        limits=Limits(external_first=True, trials=0, **limits),
    )
    bed, holder, rim, tyre = layout or (
        ("3031", "2926", "6014b", "6015") if wide else ("3020", "4600", "74967", "30028b")
    )
    lines = ["0 A comment does not consume a part index"]
    for i, stem in enumerate([rim] * 4 + [tyre] * 4 + [holder] * 2 + [plate or bed]):
        long = holder == "6157"
        y = 0 if i == 10 or long else -8
        x, z = 0, 10
        across = i == 10 and (wide or long)
        if i in (8, 9):
            side = -1 if i == 8 else 1
            across = not long
            if long:
                z += side * 60 + offset
            else:
                x += side * (30 if wide else 20)
        rot = "0 0 -1 0 1 0 1 0 0" if across else "1 0 0 0 1 0 0 0 1"
        lines.append(f"1 71 {x} {y} {z} {rot} {stem}.dat")
    e.add("synthetic", "\n".join(lines) + "\n")
    (q,) = e.run()["requests"]
    r = clip_report(q)
    checks = {row["check"]: row for row in r["results"]}
    for i, row in enumerate(checks["retention"]["evidence"]):
        row.update(tyre_ids=[i + 4], support_ids=[8 + i // 2], shaft_ids=[])
    if fault:
        fault(checks)
    e.receive(r)
    e.run()
    save(folder, e)
    return e


class AxleRefit(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

    def test_new_task_preserves_original_prompt_and_non_wheel_plates(self):
        from pipeline.refit import build

        for wide in (False, True):
            folder = self.root / str(wide)
            source(folder, wide=wide)
            original = load(folder)
            before = original.snapshot()
            e = build(original, "new")
            self.assertEqual(e.pool.state["prompt"], "A car")
            self.assertEqual(e.pool.state["preferences"], original.pool.state["preferences"])
            self.assertEqual(e.limits.initial, 0)
            self.assertFalse(e.result()["accepted"])
            self.assertIsNone(e.pool.current("C01")["report"])
            text = e.pool.current("C01")["ldr"]
            self.assertIn(original.pool.current("C01")["ldr"].splitlines()[-1], text)
            self.assertEqual(text.count("32073.dat"), 2)
            self.assertEqual(text.count("3483.dat"), 4)
            self.assertEqual(text.count("3710.dat" if wide else "3022.dat"), 2)
            self.assertNotIn("4600.dat", text)
            self.assertNotIn("2926.dat", text)
            row = e.state["axle_refits"][0]
            self.assertEqual(row["source_request"], "source-R0001")
            self.assertEqual(row["spacer_ldu"], 32 if wide else 0)
            self.assertEqual(original.snapshot(), before)
            self.assertEqual(load(folder).snapshot(), before)

    def test_no_matching_geometry_or_no_permission_never_substitutes_a_car(self):
        from pipeline.refit import build

        for i, options in enumerate(
            (
                dict(plate="3035"),
                dict(layout=("3795", "6157", "93595", "50951"), offset=20),
                dict(layout=("3020", "4600", "74967", "59895")),
                dict(keep_tyres=True),
                dict(min_studs=True),
                dict(protected=(4,)),
                dict(fault=lambda c: c["retention"]["evidence"][0].update(tyre_ids=[10])),
                dict(fault=lambda c: c["retention"]["evidence"][0].update(tyre_ids=[5])),
                dict(fault=lambda c: c["retention"]["evidence"][0].update(support_ids=[None])),
                dict(fault=lambda c: c["retention"]["evidence"][0].update(wheel_ids=[3])),
                dict(fault=lambda c: c["ground_contact"].update(status="FAIL")),
            )
        ):
            with self.subTest(i=i):
                original = source(self.root / str(i), **options)
                with self.assertRaises(ValueError):
                    build(original, "new")

    def test_additional_rims_and_longitudinal_chassis_use_local_plate_frame(self):
        from pipeline.refit import build

        for layout in (("3020", "4600", "4624", "59895"), ("3795", "6157", "93595", "50951")):
            with self.subTest(holder=layout[1]):
                old = source(self.root / layout[1], layout=layout)
                new = build(old, "challenge")
                lines = new.pool.current("C01")["ldr"].splitlines()
                axles = [l.split() for l in lines if l.endswith("32073.dat")]
                self.assertEqual(len(axles), 2)
                self.assertEqual(lines[2], old.pool.current("C01")["ldr"].splitlines()[-1])
                row = new.state["axle_refits"][0]
                self.assertEqual(row["preserved"], 1)
                if layout[1] == "6157":
                    self.assertEqual([p[2:5] for p in axles], [["0", "34", "-30"], ["0", "34", "50"]])
                    self.assertTrue(all(" ".join(p[5:14]) == "-1 0 0 0 1 0 0 0 -1" for p in axles))
                    self.assertEqual([p.split()[3] for p in lines[:2]], ["8", "8"])
                    self.assertEqual((row["added"], row["spacer_ldu"]), (17, 16))
                else:
                    self.assertEqual([p[2:5] for p in axles], [["-40", "18", "10"], ["40", "18", "10"]])
                    self.assertEqual((row["added"], row["spacer_ldu"]), (15, 0))

    def test_cli_does_not_write_inside_source_or_over_an_existing_directory(self):
        old = self.root / "old"
        source(old)
        existing = self.root / "existing"
        existing.mkdir()
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        for dest in (old, old / "child", existing):
            with self.subTest(dest=dest), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["refit", str(old), "--out", str(dest)]), 2)
        self.assertFalse((old / "child").exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_cli_requires_new_verification_and_preserves_old_report_on_failure(self):
        old = self.root / "old"
        new = self.root / "new"
        source(old)
        before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}
        args = ["refit", str(old), "--out", str(new)]
        self.assertIsNone(parser().parse_args(args).renderer)
        with patch(
            "pipeline.runtime._verify", side_effect=lambda folder, engine, q: report(q, stability="FAIL")
        ) as verify:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
        verify.assert_called_once()
        result = read(new / "decision.json")
        self.assertFalse(result["accepted"])
        self.assertFalse((new / "accepted").exists())
        self.assertIn("双轴改装", (new / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(result["used"]["checks"], 1)
        self.assertEqual(before, {p: p.read_bytes() for p in old.rglob("*") if p.is_file()})
