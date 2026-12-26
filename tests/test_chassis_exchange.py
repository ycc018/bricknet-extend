"""Test body preservation on saved, representative BrickNet outputs."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pipeline.controller import Engine, Limits
from pipeline.runtime import drive

BASE = Path(__file__).resolve().parents[1] / "experiments/phase1/generated50"


def run_case(folder, name, trials=3, text=None, **flags):
    e = Engine(
        "fixed" + name,
        "a small car",
        preferences={},
        limits=Limits(external_first=True, mechanical=True, checks=trials + 1, trials=trials, **flags),
    )
    e.add(name, text or (BASE / (name + ".ldr")).read_text(encoding="utf-8"))
    return e, drive(e, Path(folder))


class Exchange(TestCase):
    def test_missing_or_crossed_axles_need_a_unique_load_bearing_plane(self):
        from repair.chassis import exchange

        for key in ("16", "32"):
            with self.subTest(car=key), TemporaryDirectory() as tmp:
                original = (BASE / (key + ".ldr")).read_text(encoding="utf8").splitlines()
                modified = "\n".join(reversed(original))
                e, result = run_case(tmp, key, 1, text=modified)
                self.assertEqual(result["status"], "DELIVERED")
                (edit,) = result["edits"]
                self.assertEqual(edit["method"], "recovered_mounts")
                self.assertEqual(edit["action"], "REFIT_AXLES")
                self.assertEqual(edit["preserved"], len(original) - (5 if key == "16" else 10))
                self.assertEqual(result["used"]["checks"], 2)
                self.assertEqual(e.pool.current("C01")["ldr"].count("3483.dat"), 4)
        with TemporaryDirectory() as tmp:
            engine, _ = run_case(tmp, "16", 0)
            model = engine.pool.current("C01")
            wheelcount = next(r for r in model["report"]["results"] if r["check"] == "wheel_count")
            wheelcount["evidence"][0]["observed"] = 3
            self.assertIsNone(exchange(model))

    def test_competing_sockets_preserve_the_mount_and_functional_parts(self):
        for name, kept, original_drops in (
            ("12", "50950", [10]),
            ("22", "3787", [15, 16]),
            ("38", "2432", [3]),
        ):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                e, result = run_case(tmp, name, 3 if name == "22" else 2)
                self.assertEqual(result["status"], "DELIVERED", result.get("edits"))
                first, last = result["edits"][-2:]
                self.assertEqual(first["action"], "DEDUPLICATE")
                self.assertEqual(first["removed"], original_drops)
                self.assertEqual(last["action"], "REFIT_AXLES")
                self.assertIn(kept + ".dat", e.pool.current("C01")["ldr"])

    def test_overlapping_different_colours_can_be_retiled_without_losing_either(self):
        with TemporaryDirectory() as tmp:
            e, result = run_case(tmp, "47", 2)
            self.assertEqual(result["status"], "DELIVERED")
            edit = result["edits"][0]
            self.assertEqual(edit["method"], "retile_plate")
            self.assertEqual(edit["retained"], [13])
            self.assertEqual(edit["removed"], [5])
            final = e.pool.current("C01")["ldr"]
            self.assertEqual(
                sum(r.startswith("1 1 ") and r.endswith("3023b.dat") for r in final.splitlines()), 1
            )

    def test_layer_and_footprint_repairs_then_full_check(self):
        for name, first in (("21", "MOVE_OBSTACLE"), ("36", "DEDUPLICATE"), ("23", "DEDUPLICATE")):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                e, result = run_case(tmp, name)
                self.assertEqual(result["status"], "DELIVERED", result.get("edits"))
                self.assertEqual(result["edits"][0]["action"], first)
                self.assertEqual(result["edits"][-1]["action"], "REFIT_AXLES")
                self.assertEqual(result["used"]["trials"], 3 if name == "23" else 2)
                model = e.pool.current("C01")
                self.assertEqual(len(model["report"]["results"]), 13)
                if name == "23":
                    self.assertIn("3010p09.dat", model["ldr"])
                if name == "21":
                    self.assertIn("3829c01.dat", model["ldr"])

    def test_bad_mount_evidence_and_color_conflicts_do_not_authorize_deletion(self):
        from repair.mechanical import propose
        from repair.chassis import exchange

        with TemporaryDirectory() as tmp:
            e, _ = run_case(tmp, "36", 0)
            m = e.pool.current("C01")
            self.assertIsNotNone(propose(m))
            m["ldr"] = m["ldr"].replace("1 4 80 -22", "1 15 80 -22")
            self.assertIsNone(propose(m))
        with TemporaryDirectory() as tmp:
            e, _ = run_case(tmp, "31", 0)
            m = e.pool.current("C01")
            self.assertIsNotNone(exchange(m))
            rotation = next(r for r in m["report"]["results"] if r["check"] == "rotation")
            a, b = rotation["evidence"][:2]
            a["tyre_ids"], b["tyre_ids"] = b["tyre_ids"], a["tyre_ids"]
            self.assertIsNone(exchange(m))

    def test_chassis_is_matched_by_mounts_and_all_retained_poses_are_rigid(self):
        import numpy as np

        for name, removed in (("01", 6), ("02", 9), ("31", 10)):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                e, data = run_case(tmp, name, 1)
                self.assertEqual(data["status"], "DELIVERED")
                self.assertEqual(data["used"]["checks"], 2)
                self.assertEqual(data["used"]["trials"], 1)
                (edit,) = data["edits"]
                self.assertEqual(edit["action"], "REFIT_AXLES")
                self.assertEqual(len(edit["removed"]), removed)
                before = [
                    s.split()
                    for i, s in enumerate((BASE / (name + ".ldr")).read_text().splitlines())
                    if i not in edit["removed"]
                ]
                after = [s.split() for s in e.pool.current("C01")["ldr"].splitlines()][: len(before)]
                self.assertEqual([p[1::13] for p in before], [p[1::13] for p in after])
                self.assertEqual(edit["preserved"], len(before))

                def relative_poses(parts):
                    poses = np.tile(np.eye(4), (len(parts), 1, 1))
                    for m, p in zip(poses, parts):
                        m[:3, :3] = np.array(p[5:14], dtype=float).reshape(3, 3)
                        m[:3, 3] = p[2:5]
                    return np.linalg.inv(poses[0]) @ poses

                np.testing.assert_allclose(relative_poses(before), relative_poses(after), atol=1e-5)
                self.assertEqual(e.pool.current("C01")["ldr"].count("32073.dat"), 2)
                self.assertEqual(e.pool.current("C01")["ldr"].count("3483.dat"), 4)

    def test_reordered_and_rotated_assembly(self):
        from assembly.axles import line

        text = (BASE / "01.ldr").read_text()
        transformed = []
        for record in reversed(text.splitlines()):
            fields = record.split()
            x, y, z = map(float, fields[2:5])
            a, b, c, d, e, f, g, h, i = map(float, fields[5:14])
            transformed.append(
                line(fields[-1][:-4], fields[1], z + 90, y + 30, -x - 10, (g, h, i, d, e, f, -a, -b, -c))
            )
        with TemporaryDirectory() as tmp:
            _, data = run_case(tmp, "01", 1, text="\n".join(transformed))
            self.assertEqual(data["status"], "DELIVERED")

    def test_insufficient_or_inconsistent_evidence_cannot_trigger_exchange(self):
        from copy import deepcopy
        from repair.chassis import exchange

        for name in ("01", "02", "31"):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                e, data = run_case(tmp, name, 0)
                self.assertNotEqual(data["status"], "DELIVERED")
                m = deepcopy(e.pool.current("C01"))
                self.assertIsNotNone(exchange(m))
                wheel = next(r for r in m["report"]["results"] if r["check"] == "wheel_count")
                wheel["evidence"][0]["part_ids"][0] = wheel["evidence"][0]["part_ids"][1]
                self.assertIsNone(exchange(m))
        # A four-position count alone is not proof of a conventional wheel layout.
        with TemporaryDirectory() as tmp:
            e, data = run_case(tmp, "11", 1)
            self.assertFalse(data.get("edits"))
            self.assertIsNone(exchange(e.pool.current("C01")))

    def test_respects_hardware_protection(self):
        with TemporaryDirectory() as tmp:
            _, data = run_case(tmp, "31", 1, keep_tyres=True)
            self.assertEqual(data["used"]["trials"], 0)
            self.assertFalse(data["accepted"])
