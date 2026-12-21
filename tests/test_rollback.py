import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path

import bricknet as bn

from decision import rollback
from decision.rollback import static_plan
from verifier import verify


CAR = (Path(__file__).parent / "models/t0.8_10.path").read_text(encoding="utf-8")


def model(text):
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError(parsed.error)
    return bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))


class RollbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ldr = model(CAR)
        cls.report = verify(cls.ldr, required_wheels=4)

    def test_keep_count_is_first_rewritten_zero_based_step(self):
        plan = static_plan(CAR, self.ldr, self.report)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.max_keep, 16)
        self.assertEqual(plan.candidates, (16, 15, 14))
        self.assertEqual(plan.locked(22), ((15, 16), (17, 18)))
        self.assertEqual(plan.locked(17), ((15, 16),))
        self.assertEqual(plan.locked(16), ())
        for k in range(1, 17):
            kept = plan.prefix(k)
            self.assertTrue(CAR.startswith(kept))
            self.assertEqual(model(kept).splitlines(), self.ldr.splitlines()[:k])
        for bad in (-1, 0, True, 1.5, 17, 22, 26):
            with self.subTest(keep=bad), self.assertRaises(ValueError):
                plan.prefix(bad)

    def test_use_all_pairs_in_any_order_and_deduplicate(self):
        report = deepcopy(self.report)
        hits = report["checks"]["static_collision"]["collisions"]
        hits.reverse()
        hits.append(dict(parts=[16, 15]))
        plan = static_plan(CAR, self.ldr, report)
        self.assertEqual(plan.max_keep, 16)
        self.assertEqual(len(plan.pairs), 6)
        self.assertEqual(plan.locked(25), plan.pairs)
        self.assertEqual(plan.locked(0), ())
        for bad in (-1, True, 3.5, 26):
            with self.subTest(keep=bad), self.assertRaises(ValueError):
                plan.locked(bad)

    def test_earlier_duplicate_even_when_mesh_missing(self):
        report = deepcopy(self.report)
        checks = report["checks"]
        checks["duplicates"] = dict(status="FAIL", pairs=[[1, 0]])
        checks["static_collision"] = dict(status="UNKNOWN", collisions=[], missing_meshes=[1])
        plan = static_plan(CAR, self.ldr, report)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.candidates, (1,))
        self.assertEqual(plan.prefix(1), CAR.splitlines(keepends=True)[0])
        self.assertEqual(plan.locked(2), ((0, 1),))

    def test_no_position_from_unknown_or_motion_alone(self):
        report = deepcopy(self.report)
        for status in ("PASS", "UNKNOWN", "SKIPPED"):
            with self.subTest(status=status):
                report["checks"]["static_collision"] = dict(status=status, collisions=[])
                report["joints"] = [dict(rotation=dict(status="FAIL", parts=[5, 0]))]
                self.assertIsNone(static_plan(CAR, self.ldr, report))

    def test_fail_without_valid_pairs_cannot_be_trusted(self):
        for hits in ([], [{}], [dict(parts=[0, 1, 2])], [dict(parts=[2, 2])],
                     [dict(parts=[-1, 2])], [dict(parts=[0, 25])], [dict(parts=[False, 2])]):
            report = deepcopy(self.report)
            report["checks"]["static_collision"]["collisions"] = hits
            with self.subTest(hits=hits), self.assertRaises(ValueError):
                static_plan(CAR, self.ldr, report)

    def test_reordered_model_requires_explicit_instance_to_step_mapping(self):
        mapping = list(reversed(range(25)))
        lines = self.ldr.splitlines()
        reordered = "0 comment\n" + "\n".join(lines[i] for i in mapping)
        report = verify(reordered, required_wheels=4)
        with self.assertRaises(ValueError):
            static_plan(CAR, reordered, report)
        plan = static_plan(CAR, reordered, report, step_by_part=mapping)
        self.assertEqual(plan, static_plan(CAR, self.ldr, self.report))
        for bad in (mapping[:-1], [0] * 25, [False] + list(range(1, 25))):
            with self.subTest(mapping=bad), self.assertRaises(ValueError):
                static_plan(CAR, self.ldr, self.report, step_by_part=bad)

    def test_reject_bad_source_or_changed_model(self):
        for text, ldr in ((CAR + "z plate 1x2 | black\n", self.ldr),
                          (CAR, self.ldr.replace("1 71 0 0 0", "1 71 0 2 0", 1)),
                          (CAR, self.ldr + "2 4 0 0 0 8 8 8\n")):
            with self.subTest(end=text[-20:]), self.assertRaises(ValueError):
                static_plan(text, ldr, self.report)
        report = deepcopy(self.report)
        report["parts"][15] = "3020"
        with self.assertRaises(ValueError):
            static_plan(CAR, self.ldr, report)

    def test_parent_can_be_far_from_previous_step(self):
        report = deepcopy(self.report)
        report["checks"]["static_collision"]["collisions"] = [dict(parts=[10, 13])]
        plan = static_plan(CAR, self.ldr, report)
        self.assertEqual(plan.candidates, (13, 12, 1))

    def test_inconsistent_reports_are_not_usable(self):
        for key, change in (
            ("parse", {"status": "FAIL"}),
            ("parse", {"parts": 24}),
            ("static_collision", {"status": "PASS"}),
            ("static_collision", {"status": "FAILED"}),
            ("duplicates", {"status": "FAIL", "pairs": []}),
        ):
            report = deepcopy(self.report)
            report["checks"][key].update(change)
            with self.subTest(key=key, change=change), self.assertRaises(ValueError):
                static_plan(CAR, self.ldr, report)
        for key in ("static_collision", "duplicates"):
            report = deepcopy(self.report)
            del report["checks"][key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                static_plan(CAR, self.ldr, report)

    def test_replacing_only_the_four_tyres_changes_the_bound(self):
        old = "tyre 6.4 75x8 shallow offset tread with centre band"
        text = CAR.replace(old, "tyre 6 30x11")
        ldr = model(text)
        rows = list(zip(self.ldr.splitlines(), ldr.splitlines(), strict=True))
        self.assertEqual([i for i, (a, b) in enumerate(rows) if a != b], [16, 18, 22, 24])
        self.assertTrue(all(a.split()[:-1] == b.split()[:-1] for a, b in rows))
        report = verify(ldr, required_wheels=4)
        self.assertIsNone(static_plan(text, ldr, report))
        self.assertEqual(report["checks"]["static_collision"]["status"], "PASS")
        self.assertEqual(report["checks"]["wheel_count"]["status"], "PASS")
        self.assertEqual(report["status"], "UNKNOWN")

    def test_lock_is_not_a_static_collision(self):
        def sequence(name):
            path = Path(__file__).parents[1] / "axis-review" / name
            tree = bn.sample_tree(bn.parse_ldr(path.read_text()), method="bfs", seed=0)
            return bn.serialize_tree(tree)

        locked = sequence("round-cross.ldr")
        clear = sequence("round-round.ldr")
        ldr = model(locked)
        report = verify(ldr)
        self.assertIsNone(static_plan(locked, ldr, report))
        self.assertEqual(report["joints"][0]["fixed_path"], [1, 0, 2, 3])
        # 从可转对照中取已知后缀，单独检验两个位置的差别。
        for k, expected in ((3, "FAIL"), (2, "PASS")):
            cut = 2 * k - 1
            lines = locked.splitlines(keepends=True)[:cut] + clear.splitlines(keepends=True)[cut:]
            self.assertEqual(verify(model("".join(lines)))["status"], expected)

    def test_offline_example_outputs_the_actual_boundary(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rollback.main([str(Path(__file__).parent / "models/t0.8_10.path"), "--inspect", "22", "16"])
        result = json.loads(out.getvalue())
        self.assertEqual(result["max_keep"], 16)
        self.assertEqual(result["candidates"], [16, 15, 14])
        self.assertEqual(result["locked"]["22"], [[15, 16], [17, 18]])
        self.assertEqual(result["locked"]["16"], [])

    def test_offline_parse_failure_checks_the_valid_prefix_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.path"
            for n, keep in ((0, 0), (1, 1), (19, 16)):
                lines = CAR.splitlines(keepends=True)[:max(0, 2 * n - 1)]
                path.write_text("".join(lines) + "invalid node\n", encoding="utf-8")
                out = io.StringIO()
                with self.subTest(n=n), redirect_stdout(out):
                    rollback.main([str(path)])
                    result = json.loads(out.getvalue())
                    self.assertEqual(result["invalid_step"], n)
                    self.assertEqual(result["max_keep"], keep)
                    self.assertNotIn(0, result["candidates"])
                    self.assertIsNone(result["stage_one"])
