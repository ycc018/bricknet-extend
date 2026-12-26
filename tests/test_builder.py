"""Parametric vehicles are generated locally and subject to all normal checks."""

import unittest

from generators import resolve
from requirements_parser import body_color


class Builder(unittest.TestCase):
    def test_integration_chooses_the_requested_color(self):
        from pipeline.cli import _start, parser

        _, e = _start(
            parser().parse_args(
                ["run", "--generator", "builder", "--prompt", "A red car", "--body-color", "green"]
            )
        )
        e.run()
        self.assertIn("1 2 0 -56 0 ", e.pool.current("C01")["ldr"])
        self.assertEqual(e.state["generations"][0]["design"]["color"], "green")

    def test_police_lights_do_not_hide_the_requested_body_color(self):
        from generators.builder import describe

        prompt = "A white police car with a red and blue light bar."
        self.assertEqual(body_color(prompt), "white")
        self.assertEqual(describe(prompt), ("police", "white"))
        from verifier.views import RGB

        for row in resolve("builder")(prompt, "", 1)["ldr"].splitlines():
            self.assertIn(int(row.split()[1]), RGB)

    def test_description_and_palette(self):
        from generators.builder import describe

        for prompt, kind, color in [
            ("A small blue go-kart with four black wheels", "kart", "blue"),
            ("一辆蓝色的卡丁车，有四个黑色轮胎", "kart", "blue"),
            ("一辆黄色的小轿车，四个黑色轮胎", "car", "yellow"),
            ("一辆蓝色的四轮小跑车", "sport", "blue"),
            ("一辆红色的小货车", "pickup", "red"),
            ("A yellow pickup truck", "pickup", "yellow"),
            ("绿色的积木小车", "car", "green"),
            ("A white police car with a blue light bar", "police", "white"),
            ("一辆灰色的警车", "police", "grey"),
            ("橙色跑车", "sport", "orange"),
            ("A black sports car", "sport", "black"),
            ("四轮小轿车，车身颜色为蓝色", "car", "blue"),
            ("小车，红色车身，四个黑轮子", "car", "red"),
            ("红色的乐高积木车，轮胎是黑色", "car", "red"),
            ("A compact green four-wheeled vehicle", "car", "green"),
            ("漂亮的黄色的四轮车", "car", "yellow"),
            ("带四个车轮的绿色小汽车", "car", "green"),
            ("蓝色的小皮卡，轮胎是黑色的", "pickup", "blue"),
        ]:
            self.assertEqual(body_color(prompt), color)
            self.assertEqual(describe(prompt), (kind, color))
        self.assertIsNone(body_color("一辆小车，配蓝色轮胎"))
        self.assertIsNone(body_color("A red and yellow car"))
        self.assertIsNone(body_color("A car with blue wheels"))

    def test_no_fabricated_support_for_other_tasks(self):
        obj = resolve("builder")
        for phrase in [
            "A six-wheel truck",
            "一辆三轮车",
            "a castle",
            "八轮赛车",
            "a car without wheels",
            "两只车轮的小轿车",
            "a car with 6 black rubber tires",
            "A three-wheeled vehicle",
            "一辆警车不要轮胎",
            "一辆没有车轮的跑车",
            "一辆小车，要有六个橡胶轮胎",
        ]:
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                obj(phrase, "", 3)
        with self.assertRaises(ValueError):
            obj("A white car", "not empty", 1)

    def test_determinism_variant_and_independent_plugin(self):
        obj = resolve("builder")
        self.assertEqual(obj.full_cap, 0)
        self.assertFalse(obj.supports_prefix)
        self.assertIn("builder", obj.identity)
        for prompt in ("A red car", "一辆白色警车", "A blue go-kart", "黄色小货车", "橙色跑车"):
            a, b = [obj(prompt, "", seed) for seed in (0, 1)]
            self.assertEqual(a, obj(prompt, "", 0))
            self.assertNotEqual(a["ldr"], b["ldr"])
            self.assertEqual((a["tokens"], a["truncated"]), (0, False))
            for case, wheelbase in ((a, 120), (b, 80)):
                self.assertEqual(case["ldr"].count("3483.dat"), 4)
                self.assertEqual(case["ldr"].count("3482.dat"), 4)
                self.assertEqual(case["ldr"].count("44294.dat"), 2)
                rims = [row.split() for row in case["ldr"].splitlines() if row.endswith("3482.dat")]
                self.assertEqual({abs(int(r[4])) for r in rims}, {51})
                self.assertEqual({abs(int(r[2])) for r in rims}, {wheelbase // 2})
                self.assertEqual(case["design"]["wheelbase_ldu"], wheelbase)
                if prompt == "橙色跑车":
                    self.assertIn("3297.dat", case["ldr"])

    def test_missing_wheel_is_repaired_on_wide_axles(self):
        from pipeline.controller import Engine, Limits
        from pipeline.runtime import drive
        from tempfile import TemporaryDirectory
        from pathlib import Path

        text = resolve("builder")("一辆蓝色的小车", "", 0)["ldr"]
        self.assertIn("44294.dat", text)
        for action, remove in (
            ("ADD_WHEEL", {"3482.dat", "3483.dat"}),
            ("ADD_TYRE", {"3483.dat"}),
            ("REPLACE_BEARING", set()),
        ):
            with self.subTest(action=action), TemporaryDirectory() as tmp:
                damaged = "".join(
                    s + "\n"
                    for s in text.splitlines()
                    if not (s.split()[-1] in remove and s.split()[2:5] == ["60", "-38", "51"])
                )
                if not remove:
                    damaged = damaged.replace("3700.dat", "32064b.dat", 1)
                e = Engine(
                    "test",
                    "A car",
                    preferences={},
                    limits=Limits(external_first=True, mechanical=True, trials=1, checks=2),
                )
                e.add("input", damaged)
                result = drive(e, Path(tmp))
                self.assertEqual(result["status"], "DELIVERED")
                self.assertEqual(result["edits"][0]["action"], action)
                self.assertEqual(sorted(e.pool.current("C01")["ldr"].splitlines()), sorted(text.splitlines()))

    def test_sample_of_each_style_passes_all_mechanics(self):
        from verifier import verify

        obj = resolve("builder")
        from itertools import product

        for prompt, seed in product(
            ("A red car", "一辆白色警车", "A blue go-kart", "黄色小货车", "橙色跑车"), range(2)
        ):
            with self.subTest(prompt=prompt, seed=seed):
                ldr = obj(prompt, "", seed)["ldr"]
                report = verify(ldr, required_wheels=4, roll=True)
                issues = [k for k, v in report["checks"].items() if v["status"] != "PASS"]
                self.assertEqual(report["status"], "PASS", issues)
                self.assertEqual(issues, [])
