"""同一双轴四轮架的三种故障。测试顺序由 BFS 构造，不作为真实生成历史。"""

import io
import json
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path

import bricknet as bn

from decision import rollback
from decision.scope import targets
from verifier import verify


MODELS = Path(__file__).parent / "models"


def sequence(ldr, seed=0):
    tree = bn.sample_tree(bn.parse_ldr(ldr), method="bfs", seed=seed)
    return bn.serialize_tree(tree)


def assembly(text):
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError(parsed.error)
    return bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))


BASE = (MODELS / "two-axles.ldr").read_text().replace("-40 ", "-20 ")
GOOD = sequence(BASE)
RUB = sequence(BASE.replace("-20 -14 -31 ", "-20 -14 -28 "))
LOCK = sequence(BASE.replace("-20 -24 10 1 0 0 0 1 0 0 0 1 3700.dat",
                             "-20 -24 10 1 0 0 0 1 0 0 0 1 32064b.dat"))
CLOSE_LDR = BASE.replace(" 40 ", " 20 ")
CLOSE = sequence(CLOSE_LDR)
MOVE_A = sequence(CLOSE_LDR.replace("-20 ", "-40 "))


def attempt(text, control, keep):
    """用已知可行的后缀隔离截断位置的影响。"""
    cut = 2 * keep - 1
    whole = text.splitlines(keepends=True)[:cut] + control.splitlines(keepends=True)[cut:]
    return verify(assembly("".join(whole)), required_wheels=4)["status"]


class ScopeTests(unittest.TestCase):
    def options(self, text, *, required=4):
        ldr = assembly(text)
        report = verify(ldr, required_wheels=required)
        return rollback.scope_options(text, ldr, report)

    def test_motion_contact_has_two_sides_and_a_single_rim_can_clear_it(self):
        options = self.options(RUB)
        self.assertEqual({o.reason for o in options if o.parts == (7,)}, {"STATIC_COLLISION","ROTATION_BLOCKED"})
        rim, = [o for o in options if o.parts == (7,) and o.reason == "ROTATION_BLOCKED"]
        self.assertEqual((rim.level, rim.reason, rim.keep), ("PART", "ROTATION_BLOCKED", 7))
        self.assertEqual(rim.also_rewritten, (8, 9, 10))
        self.assertIn(("MOUNT", (1,)), [(o.level, o.parts) for o in options])
        self.assertEqual(attempt(RUB, GOOD, 8), "FAIL")
        self.assertEqual(attempt(RUB, GOOD, 7), "PASS")

    def test_two_locked_wheels_point_to_one_chassis_mount(self):
        report = verify(assembly(LOCK), required_wheels=4)
        self.assertEqual(report["joints"][0]["fixed_path"], [1, 0, 2, 5])
        self.assertEqual(report["joints"][0]["wheels"], [7, 8])
        self.assertEqual(report["joints"][1]["status"], "PASS")
        # 生成树只把轴挂在 1 上，另一处支座来自恢复后的连接图。
        self.assertEqual(bn.parse_sample(LOCK).tree.edges[4].parent, 1)
        options = self.options(LOCK)
        self.assertEqual(len(options), 1)
        mount = options[0]
        self.assertEqual((mount.level, mount.reason, mount.parts, mount.keep),
                         ("MOUNT", "AXIS_LOCKED", (2,), 2))
        self.assertEqual(attempt(LOCK, GOOD, 5), "FAIL")
        self.assertEqual(attempt(LOCK, GOOD, 2), "PASS")

    def test_wheel_clip_position_and_unknown_retention_are_distinct(self):
        clip = (MODELS / "wheel-clip.ldr").read_text()
        self.assertEqual(self.options(sequence(clip), required=1), [])
        for x in (32, 34):
            with self.subTest(x=x):
                unseated = clip.replace("30 21", f"{x} 21")
                text = sequence(unseated)
                options = self.options(text, required=1)
                self.assertEqual([(o.level, o.reason, o.parts, o.keep) for o in options],
                                 [("MOUNT", "CLIP_NOT_SEATED", (1, 2), 1)])
                rim_only = unseated.replace(f"{x} 21", "30 21", 1)
                checks = verify(rim_only, required_wheels=1)["checks"]
                self.assertEqual(checks["clip_fit"]["status"], "PASS")
                self.assertEqual(checks["static_collision"]["status"], "FAIL")
                self.assertEqual(checks["connectivity"]["status"], "FAIL" if x == 34 else "PASS")

    def test_cross_twist_goes_to_the_mount_not_the_other_axle(self):
        twist = GOOD.replace("flip 270 -31", "flip 274 -31", 1)
        opts = self.options(twist)
        self.assertEqual([(o.level, o.reason, o.parts, o.keep) for o in opts],
                         [("MOUNT", "CROSS_MISALIGNED", (7,), 7)])
        self.assertEqual(attempt(twist, GOOD, 7), "PASS")
        self.assertEqual(attempt(twist, GOOD, 8), "FAIL")

    def test_unknown_cross_fit_does_not_trigger_a_rollback(self):
        shallow = GOOD.replace("regular 90 31", "regular 90 58", 1)
        self.assertEqual(verify(assembly(shallow), required_wheels=4)["status"], "UNKNOWN")
        self.assertEqual(self.options(shallow), [])

    def test_missing_bush_has_no_confirmed_old_part_to_rewrite(self):
        missing = (MODELS / "missing-bush.ldr").read_text()
        self.assertEqual(self.options(sequence(missing), required=None), [])
        self.assertEqual(self.options(GOOD), [])

    def test_independent_axles_offer_two_distinct_translations(self):
        options = self.options(CLOSE)
        modules = [o for o in options if o.level == "MODULE"]
        self.assertEqual([(o.parts, o.keep, o.also_rewritten) for o in modules], [
            ((3, 4, 6, 9, 10), 3, (5, 7, 8)),
            ((1, 2, 5, 7, 8), 1, (3, 4, 6, 9, 10)),
        ])
        for option, control in zip(modules, [GOOD, MOVE_A], strict=True):
            changed = tuple(i for i, (a, b) in enumerate(zip(assembly(CLOSE).splitlines(),
                                                            assembly(control).splitlines())) if a != b)
            self.assertEqual(option.parts, changed)
            self.assertEqual(attempt(CLOSE, control, option.keep), "PASS")
            self.assertEqual(attempt(CLOSE, control, option.keep + 1), "FAIL")

    def test_assembly_order_must_not_determine_the_cut(self):
        rows = assembly(CLOSE).splitlines()
        steps = list(reversed(range(len(rows))))
        reordered = "\n".join(rows[i] for i in steps)
        report = verify(reordered, required_wheels=4)
        with self.assertRaises(ValueError):
            rollback.scope_options(CLOSE, reordered, report)
        options = rollback.scope_options(CLOSE, reordered, report, step_by_part=steps)
        self.assertEqual([(o.keep, sorted(steps[i] for i in o.parts)) for o in options if o.level == "MODULE"],
                         [(3, [3, 4, 6, 9, 10]), (1, [1, 2, 5, 7, 8])])

    def test_shared_rim_in_two_collisions_does_not_mean_an_axle_fault(self):
        oversized = GOOD.replace("wheel rim 8x17.5 with axlehole", "wheel rim 14x18 with axlehole", 1)
        report = verify(assembly(oversized), required_wheels=4)
        self.assertEqual([c["parts"] for c in report["checks"]["static_collision"]["collisions"]],
                         [[0, 7], [1, 7]])
        options = self.options(oversized)
        self.assertEqual([(o.level, o.parts, o.keep) for o in options], [("PART", (7,), 7)])

    def test_car_repeated_tyre_faults_need_not_merge_its_four_joints(self):
        car = (MODELS / "t0.8_10.path").read_text(encoding="utf-8")
        options = self.options(car)
        self.assertEqual([(o.level, o.parts, o.keep) for o in options],
                         [("PART", (16, 18, 22, 24), 16),
                          ("MOUNT", (15, 16, 17, 18, 21, 22, 23, 24), 15)])

    def test_duplicate_group_preserves_earliest_copy_even_if_reordered(self):
        duplicate = GOOD + "l wheel rim 8x17.5 with axlehole | black\nf axle axle a cross a flip 270 -31\n"
        rows = assembly(duplicate).splitlines()
        for mapping in (list(range(12)), list(reversed(range(12)))):
            ldr = "\n".join(rows[i] for i in mapping)
            report = verify(ldr, required_wheels=4)
            options = rollback.scope_options(duplicate, ldr, report, step_by_part=mapping)
            self.assertEqual([(o.reason, o.parts, o.keep) for o in options],
                             [("DUPLICATE", (mapping.index(11),), 11)])

    def test_motion_report_is_not_a_source_of_candidates_for_an_auxiliary_joint(self):
        report = verify(assembly(RUB), required_wheels=4)
        report["joints"][0]["target"] = False
        self.assertEqual(list(targets(report)), [("PART", "STATIC_COLLISION", {7})])

    def test_shared_support_prevents_claiming_independent_axle_translations(self):
        report = verify(assembly(CLOSE), required_wheels=4)
        original = deepcopy(report)
        index = report["joints"][1]["edges"][0]
        report["connections"][index]["parts"][0] = 1
        self.assertEqual(list(targets(report)), [])
        self.assertEqual(len(list(targets(original))), 2)

    def test_two_crossing_axles_do_not_imply_a_wheelbase_problem(self):
        report = verify(assembly(CLOSE), required_wheels=4)
        report["joints"][1]["direction"] = [1.0, 0.0, 0.0]
        self.assertEqual(list(targets(report)), [])
        report["joints"][1]["direction"] = [0.0, 0.0, -1.0]
        self.assertEqual(len(list(targets(report))), 2)

    def test_an_earlier_independent_fault_caps_the_cut_but_not_the_local_edit(self):
        ldr = assembly(RUB)
        report = verify(ldr, required_wheels=4)
        # 合成另一处错误，验证合并规则。实际几何对照见其他测试。
        report["checks"]["static_collision"] = dict(status="FAIL", collisions=[dict(parts=[1, 3])])
        opts = rollback.scope_options(RUB, ldr, report)
        rim, = [o for o in opts if o.parts == (7,)]
        self.assertEqual(rim.keep, 3)
        self.assertIn(3, rim.also_rewritten)
        self.assertEqual(rim.untouched_static, ((1, 3),))

    def test_dependencies_in_the_tree_are_distinct_from_mechanical_scope(self):
        ldr = assembly(RUB)
        options = rollback.scope_options(RUB, ldr, verify(ldr, required_wheels=4))
        support, = [o for o in options if o.parts == (1,)]
        self.assertEqual(support.dependent_parts, (5, 7, 8))
        # 另一个支座仍把这根轴接在底板上。
        self.assertEqual(support.remaining_components, 1)
        self.assertEqual([o.dependent_parts for o in self.options(CLOSE)], [(), ()])

    def test_single_obstruction_may_also_connect_other_branches(self):
        car = (MODELS / "t0.8_10.path").read_text(encoding="utf-8")
        ldr = assembly(car)
        report = verify(ldr, required_wheels=4)
        # 合成两个接触点，仅用于测 14 号带轮销板的真实连接和生成依赖。
        report["checks"]["static_collision"] = dict(status="FAIL",
                                                     collisions=[dict(parts=[13, 14]), dict(parts=[14, 15])])
        opts = rollback.scope_options(car, ldr, report)
        plate, = [o for o in opts if o.parts == (14,)]
        self.assertEqual(plate.remaining_components, 3)
        self.assertEqual(plate.dependent_parts, (15, 16, 17, 18))
        self.assertNotIn(19, plate.dependent_parts)

    def test_root_is_a_local_target_but_cannot_be_a_rollback_prefix(self):
        arm = sequence((MODELS / "arm-blocked.ldr").read_text())
        opts = self.options(arm, required=None)
        base, = [o for o in opts if o.parts == (0,)]
        self.assertEqual(base.keep, 0)
        self.assertFalse(base.can_rollback)
        self.assertTrue(any(o.can_rollback for o in opts))

    def test_do_not_guess_targets_from_malformed_evidence(self):
        ldr = assembly(RUB)
        report = verify(ldr, required_wheels=4)
        for parts in ([1], [True, 2], [3, 3], [1, -1], [1, 11]):
            report["joints"][0]["rotation"]["parts"] = parts
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                rollback.scope_options(RUB, ldr, report)

    def test_no_guess_on_missing_or_inconsistent_stage_one_report(self):
        ldr = assembly(LOCK)
        report = verify(ldr, required_wheels=4)
        for change in (dict(status="UNKNOWN"), dict(status="PASS"), dict(status="invalid"),
                       dict(joints=None), dict(parts=None), dict(connections=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                rollback.scope_options(LOCK, ldr, {**report, **change})
        for key in ("mechanism", "fixed_fit"):
            broken = deepcopy(report)
            del broken["checks"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                rollback.scope_options(LOCK, ldr, broken)

    def test_mechanical_only_can_supply_a_valid_prefix_without_a_static_plan(self):
        ldr = assembly(LOCK)
        report = verify(ldr, required_wheels=4)
        self.assertIsNone(rollback.static_plan(LOCK, ldr, report))
        option, = rollback.scope_options(LOCK, ldr, report)
        self.assertEqual(assembly(option.prefix()).splitlines(), ldr.splitlines()[:2])
        for o in self.options(sequence((MODELS / "arm-blocked.ldr").read_text()), required=None):
            if o.keep == 0:
                with self.assertRaises(ValueError):
                    o.prefix()

    def test_cli_can_show_both_levels(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rollback.main([str(MODELS / "t0.8_10.path"), "--scopes"])
        scopes = json.loads(out.getvalue())["scopes"]
        self.assertEqual([o["keep"] for o in scopes], [16, 15])
        self.assertEqual([o.get("can_rollback") for o in scopes], [True, True])
