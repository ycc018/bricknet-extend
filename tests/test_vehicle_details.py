"""Only report parts or patterns that are present in the current LDraw version."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from generators.builder import Builder
from requirements_parser.details import inspect_details


def details(prompt, ldr):
    return {v["key"]: v for v in inspect_details(prompt, ldr)}


class RequestedDetails(unittest.TestCase):
    def setUp(self):
        self.car = Builder()("A red car", "", 0)["ldr"]
        self.kart = Builder()("A blue kart", "", 0)["ldr"]
        self.sport = Builder()("A green sports car", "", 0)["ldr"]
        self.pickup = Builder()("A yellow pickup", "", 0)["ldr"]

    def test_direction_and_seat_counts_come_from_parts_not_prompt(self):
        prompt = "A red two-seat go-kart with a steering wheel."
        actual = details(prompt, self.kart)
        self.assertTrue(actual["steering"]["matched"])
        self.assertEqual(actual["seat"]["observed"], 1)
        self.assertEqual(actual["seat"]["requested"], 2)
        self.assertFalse(actual["seat"]["matched"])
        for key, row in actual.items():
            self.assertTrue(row["ids"])
            expected = "3829c01.dat" if key == "steering" else "4079.dat"
            self.assertTrue(all(self.kart.splitlines()[i].endswith(expected) for i in row["ids"]))
        self.assertFalse(details("卡丁车，两个座位，带方向盘", self.car)["steering"]["matched"])
        self.assertTrue(details("一辆车，1个座椅和方向盘", self.kart)["seat"]["matched"])
        self.assertFalse(details("带双座和方向盘的小车", self.kart)["seat"]["matched"])
        self.assertFalse(details("一辆车，座椅和方向盘", "1 malformed\n0 4079.dat")["steering"]["matched"])
        self.assertFalse(
            details(prompt, self.kart.replace("3829c01.dat", "30640.dat"))["steering"]["matched"]
        )
        self.assertFalse(details("two seats", self.kart + self.kart)["seat"]["matched"])

    def test_two_seats_require_real_geometry_and_both_wheelbases_still_roll(self):
        from decision.contract import REQUIRED
        from pipeline.controller import Engine, Limits
        from pipeline.runtime import drive

        builder = Builder()
        for prompt, seed in (
            ("A red two-seat go-kart with a steering wheel.", 0),
            ("绿色双座卡丁车，带方向盘和四只黑色轮胎", 1),
        ):
            with self.subTest(prompt=prompt), TemporaryDirectory() as tmp:
                proposed = builder(prompt, "", seed)
                self.assertEqual(proposed["design"]["seats"], 2)
                self.assertEqual(proposed["ldr"].count("4079.dat"), 2)
                self.assertEqual(proposed["ldr"].count("3829c01.dat"), 1)
                hints = details(prompt, proposed["ldr"])
                self.assertTrue(hints["seat"]["matched"] and hints["steering"]["matched"])
                self.assertIn("1 4 0 -56" if seed == 0 else "1 2 0 -56", proposed["ldr"])
                engine = Engine("two-seats", prompt, limits=Limits(external_first=True), preferences={})
                engine.add("two-seats", proposed["ldr"])
                result = drive(engine, Path(tmp))
                self.assertEqual(result["status"], "DELIVERED", result["candidates"])
                self.assertEqual(
                    sum(
                        k in REQUIRED and v["status"] == "PASS"
                        for k, v in next(iter(result["reports"].values())).items()
                    ),
                    13,
                )
        with self.assertRaisesRegex(ValueError, "座"):
            builder("A three-seat go-kart", "", 0)
        self.assertEqual(builder("A single-seat blue kart", "", 0)["ldr"], self.kart)

    def test_hints_are_conditional_conservative_and_independent_of_vision(self):
        self.assertEqual(inspect_details("一辆黄色小车", self.car), [])
        self.assertEqual(inspect_details("a car without a steering wheel", self.kart), [])
        self.assertEqual(inspect_details("不要尾翼的跑车", self.sport), [])
        self.assertTrue(details("a clear windshield", self.car)["screen"]["matched"])
        self.assertFalse(details("透明挡风玻璃", self.car.replace("1 47 ", "1 4 "))["screen"]["matched"])
        self.assertFalse(details("a windshield", self.kart)["screen"]["matched"])
        self.assertTrue(details("红蓝警灯", Builder()("白色警车", "", 0)["ldr"])["lightbar"]["matched"])
        self.assertFalse(details("red and blue light bar", self.kart)["lightbar"]["matched"])

    def test_patterns_depend_on_layout_not_model_name_or_parts_alone(self):
        for prompt, key, ldr, old, new in [
            ("小车带黑色尾翼", "spoiler", self.sport, "1 0 -90 -96 30", "1 0 -50 -96 30"),
            ("a pickup with an open cargo bed", "bed", self.pickup, " -40 -104 30", " -60 -104 30"),
        ]:
            with self.subTest(prompt=prompt):
                self.assertIn(old, ldr)
                self.assertTrue(details(prompt, ldr)[key]["matched"])
                self.assertTrue(details(prompt, "\n".join(reversed(ldr.splitlines())))[key]["matched"])
                self.assertFalse(details(prompt, ldr.replace(old, new))[key]["matched"])
                self.assertFalse(details(prompt, self.car)[key]["matched"])
        self.assertFalse(
            details("a black rear spoiler", self.sport.replace("1 0 -90", "1 4 -90"))["spoiler"]["matched"]
        )
        self.assertFalse(
            details("开放式货斗", self.pickup + "1 4 -40 -128 0 1 0 0 0 1 0 0 0 1 3020.dat")["bed"]["matched"]
        )

    def test_roof_color_is_distinct_from_main_color_and_does_not_leak_into_repaint(self):
        from requirements_parser import body_color

        green = "一辆绿色小轿车，带白色车顶和黑色轮胎"
        blue = "A compact blue car with a flat hood and a white roof on four black tires."
        for prompt, color in [(green, "green"), (blue, "blue")]:
            self.assertEqual(body_color(prompt), color)
            model = Builder()(prompt, "", 1)["ldr"]
            result = details(prompt, model)["roof"]
            self.assertTrue(result["matched"])
            self.assertEqual(len(result["ids"]), 2)
            self.assertTrue(all(model.splitlines()[i].startswith("1 15 ") for i in result["ids"]))
            from repair.mechanical import match_paint

            self.assertTrue(details(prompt, match_paint(model, "red")[0])["roof"]["matched"])
            self.assertFalse(details(prompt, self.car)["roof"]["matched"])
            self.assertFalse(details(prompt, self.pickup)["roof"]["matched"])
            self.assertFalse(details(prompt, self.kart)["roof"]["matched"])
        self.assertEqual(details("A car with a roof", self.car)["roof"]["matched"], True)
        self.assertEqual(details("A black car with a black roof", self.car)["roof"]["matched"], False)

    def test_summary_and_dashboard_keep_missing_details_separate_from_acceptance(self):
        from pipeline.controller import Engine, Limits
        from pipeline.runtime import drive
        from pipeline.dashboard import publish
        from pipeline.files import load
        import json

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            engine = Engine(
                "parts", "双座卡丁车，带方向盘", limits=Limits(external_first=True), preferences={}
            )
            engine.add("kart", self.kart)
            result = drive(engine, folder)
            publish(folder)
            self.assertEqual(result["status"], "DELIVERED")
            self.assertEqual(load(folder).state["status"], "DELIVERED")
            self.assertIn("座位", (folder / "README.md").read_text("utf8"))
            self.assertIn("待确认", (folder / "README.md").read_text("utf8"))
            report = json.loads((folder / "decision.json").read_text("utf8"))
            self.assertEqual(report["requested_details"]["C01"], inspect_details(result["prompt"], self.kart))
            self.assertIn("需求细节", (folder / "index.html").read_text("utf8"))
