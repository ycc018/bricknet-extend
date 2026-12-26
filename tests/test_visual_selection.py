"""Visual search is bounded and never licenses an unverified assembly."""

import unittest
from pipeline.controller import Engine, Limits
from test_decision_contract import complete
from test_generators import Samples, GOOD, draw

SECOND = GOOD.replace("1 4 ", "1 14 ")


def respond(engine, q, outcome, *, score=0.2, code=None, **required):
    rep = complete(q, appearance=outcome, **required)
    item = next(v for v in rep["results"] if v["check"] == "appearance")
    item["code"] = (
        code or {"PASS": "OK", "FAIL": "APPEARANCE_MISMATCH", "UNKNOWN": "APPEARANCE_VIEW_CONFLICT"}[outcome]
    )
    if score is not None:
        item["evidence"] = [{"score": score}]
    if q["schema_version"] == "0.1":
        rep["unsupported"] = []
    engine.receive(rep)


def make(*samples, **kwargs):
    sampler = Samples(draw(GOOD), *samples)
    return Engine(
        "visual",
        "A red car",
        limits=Limits(initial=1, external_first=True, resamples=len(samples), prefer_visual=True, **kwargs),
        sampler=sampler,
        preferences={"appearance": {"min_score": 0.5}},
    )


class VisualSelection(unittest.TestCase):
    def test_opt_in_then_stop_on_better_feasible_car(self):
        engine = make(draw(SECOND), draw(SECOND))
        respond(engine, engine.run()["requests"][0], "UNKNOWN", score=0.54)
        current = engine.run()
        self.assertEqual(current["status"], "WAITING")
        self.assertEqual(len(current["requests"]), 1)
        self.assertEqual(current["requests"][0]["candidate_id"], "C02")
        self.assertEqual(engine.run()["requests"], current["requests"])
        self.assertEqual(len(engine.sampler.calls), 2)
        restored = Engine.restore(engine.snapshot(), sampler=engine.sampler)
        respond(restored, current["requests"][0], "PASS", score=0.9)
        final = restored.run()
        self.assertEqual(final["accepted"][0]["candidate_id"], "C02")
        self.assertEqual(final["status"], "DELIVERED")
        self.assertEqual(final["used"]["resamples"], 1)
        self.assertEqual(final["used"]["checks"], 2)
        self.assertEqual(final["used"]["trials"], 0)
        self.assertEqual(len(engine.sampler.calls), 2)

    def test_failure_and_duplicate_preserve_first_car(self):
        engine = make(draw(GOOD), draw(SECOND))
        respond(engine, engine.run()["requests"][0], "FAIL")
        second = engine.run()
        self.assertEqual(second["generations"][1]["error"], "DUPLICATE")
        respond(engine, second["requests"][0], "PASS", score=0.95, retention="FAIL")
        final = engine.run()
        self.assertEqual(final["used"]["checks"], 2)
        self.assertEqual(final["accepted"][0]["candidate_id"], "C01")
        self.assertEqual(final["used"]["trials"], 0)
        self.assertEqual(final["status"], "DELIVERED")

    def test_invalid_generation_or_timeout_does_not_lose_good_car(self):
        for case in ("timeout", "sampler", "invalid"):
            engine = make(
                draw(SECOND)
                if case == "timeout"
                else {}
                if case == "sampler"
                else dict(rejected="INSUFFICIENT_BODY", tokens=32, truncated=False)
            )
            respond(engine, engine.run()["requests"][0], "FAIL")
            result = engine.run()
            if case == "timeout":
                self.assertEqual(result["status"], "WAITING")
                engine.used["seconds"] = engine.limits.seconds + 1
                result = engine.run()
            self.assertEqual(result["status"], "DELIVERED")
            self.assertEqual(result["accepted"][0]["candidate_id"], "C01")
            self.assertFalse(result["requests"])

    def test_do_not_sample_if_missing_evidence_or_budget_or_already_satisfied(self):
        for state, code, kwargs in [
            ("UNKNOWN", "MISSING_VISUAL_MODEL", {}),
            ("UNKNOWN", "DESCRIPTION_TOO_LONG", {}),
            ("PASS", "OK", {}),
            ("FAIL", "APPEARANCE_MISMATCH", dict(checks=1)),
        ]:
            engine = make(draw(SECOND), **kwargs)
            respond(engine, engine.run()["requests"][0], state, code=code, score=None)
            final = engine.run()
            self.assertEqual(final["status"], "DELIVERED")
            self.assertEqual(final["used"]["resamples"], 0)

    def test_unselected_option_preserves_early_exit_and_no_visual_conflict(self):
        from pipeline.launcher import arguments
        from pipeline.cli import parser, _start

        sampler = Samples(draw(GOOD), draw(SECOND))
        engine = Engine(
            "default",
            "A red car",
            limits=Limits(initial=1, external_first=True, resamples=1),
            sampler=sampler,
            preferences={"appearance": {"min_score": 0.5}},
        )
        respond(engine, engine.run()["requests"][0], "FAIL")
        self.assertEqual(engine.run()["used"]["resamples"], 0)
        for mode, visual, want in [
            ("hybrid", True, True),
            ("builder", True, False),
            ("bricknet", False, False),
            ("bricknet", True, True),
        ]:
            args = arguments("A red car", generator=mode, render="off", visual=visual, prefer_visual=True)
            self.assertEqual(parser().parse_args(args).prefer_visual, want)
        with self.assertRaisesRegex(ValueError, "视觉|外观"):
            _start(parser().parse_args(["run", "--prompt", "A car", "--no-visual", "--prefer-visual"]))
