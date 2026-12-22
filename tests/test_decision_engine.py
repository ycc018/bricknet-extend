"""Two loops, local verifier, external snapshots and deterministic generation substitutes."""

import json
import unittest

from test_decision_contract import MODELS, complete

LDR = (MODELS / "two-axles.ldr").read_text(encoding="utf-8")
KART = (MODELS / "n10-12101-0.path").read_text(encoding="utf-8")
TRUCK = (MODELS / "n09-12203-0.path").read_text(encoding="utf-8")


class Fake:
    identity = "simulated"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, caption, prefix, seed):
        self.calls.append((caption, prefix, seed))
        return self.outputs.pop(0)


def local():
    from decision.repairability import RepairStudy

    return RepairStudy(KART)


def engine(sampler=None, **options):
    from pipeline.controller import Engine, Limits

    return Engine("example", "A car", limits=Limits(**options), sampler=sampler)


def partially_repaired():
    """The two frozen tyres must already be small to continue at part 12 under 0.5 LDU."""
    from decision.mechanical_probes import _decode, retyre
    from decision.repairability import RepairStudy

    return RepairStudy(_decode(retyre(local().tree, {7: "50951", 9: "50951"}))[0])


class Scheduling(unittest.TestCase):
    def test_external_only_collision_evidence_can_propose_a_new_copy(self):
        from decision.mechanical_probes import _decode, retyre

        s = local()
        seq, ldr = _decode(retyre(s.tree, {12: "50951", 14: "50951"}))
        e = engine(external_first=True, trials=16)
        cid, _ = e.add("two changed tyres", ldr, seq)
        (q,) = e.run()["requests"]
        report = complete(q, sweep="FAIL")
        sweep = next(r for r in report["results"] if r["check"] == "sweep")
        sweep.update(
            code="INITIAL_INTERFERENCE",
            evidence=[
                {"part_ids": [9, 12], "first_blocked_deg": 0},
                {"part_ids": [14, 7], "first_blocked_deg": 0},
            ],
        )
        self.assertTrue(e.receive(report))
        result = e.run()
        self.assertEqual(result["status"], "WAITING")
        self.assertEqual(result["accepted"], [])
        self.assertEqual(result["requests"][0]["version"], 2)
        self.assertEqual(e.pool.current(cid)["parent_version"], 1)
        self.assertTrue(all(f["category"] == "A4a" for f in result["searches"][0]["findings"]))
        self.assertEqual(result["searches"][0]["source_request"], q["request_id"])
        self.assertNotEqual(e.pool.current(cid)["ldr"], ldr)
        self.assertEqual(e.pool.candidates[cid]["versions"]["1"]["requests"][q["request_id"]]["report"], report)

    def test_external_only_lock_must_not_be_relabelled_as_local_tyre_failure(self):
        s = local()
        e = engine(external_first=True, trials=2)
        e.add("one", s.ldr, s.text)
        (q,) = e.run()["requests"]
        report = complete(q, rotation="FAIL")
        next(x for x in report["results"] if x["check"] == "rotation").update(
            code="AXIS_LOCKED", evidence=[{"part_ids": [1, 5, 6]}]
        )
        e.receive(report)
        r = e.run()
        self.assertEqual(r["used"]["trials"], 0)
        self.assertEqual(r["candidates"][0]["failed"], ["rotation"])
        self.assertEqual(r["accepted"], [])

    def test_queued_reports_reached_at_deadline_do_not_remain_live(self):
        from unittest.mock import patch

        e = engine(external_first=True, seconds=20)
        e.add("one", LDR)
        with patch.object(e, "expired", side_effect=[False, False, True, True]):
            r = e.run()
        self.assertEqual(r["reason"], "TIME_BUDGET")
        self.assertEqual(r["requests"], [])

    def test_straight_roll_failure_does_not_trigger_static_only_repair(self):
        s = local()
        e = engine(external_first=True)
        e.add("kart", s.ldr, s.text)
        (q,) = e.run()["requests"]
        self.assertTrue(e.receive(complete(q, straight_roll="FAIL")))
        r = e.run()
        self.assertEqual(r["used"]["trials"], 0)
        self.assertEqual(r["status"], "STOPPED")

    def test_unavailable_sampler_is_explained_and_known_failure_remains(self):
        s = local()
        e = engine(rollbacks=1, trials=0)
        e.add("kart", s.ldr, s.text)
        r = e.run()
        self.assertEqual(r["reason"], "GENERATOR_UNAVAILABLE")
        self.assertEqual(r["used"]["tokens"], 0)
        self.assertEqual(r["candidates"][0]["outcome"], "FAILED")

    def test_full_reports_can_advance_to_alternatives_and_reject_old_version(self):
        from decision.mechanical_probes import _decode, retyre, stud_move
        from verifier import verify

        s = local()
        e = engine()
        cid, _ = e.add("kart", s.ldr, s.text)
        for tree in (retyre(s.tree, {i: "50951" for i in (7, 9, 12, 14)}), stud_move(s.tree, 5, (0, 3, 90))):
            seq, geo = _decode(tree)
            v = e.pool.revise(cid, 1, geo, seq, "LOCAL_REPAIR", activate=False)
            e.pool.record_local(cid, v, verify(geo, required_wheels=4))
        e.pool.select(cid, 2)
        e.state["alternatives"][cid] = [3]
        (q,) = e.run()["requests"]
        e.receive(complete(q, ground_contact="FAIL"))
        r = e.run()
        self.assertEqual(r["requests"][0]["version"], 3)
        self.assertFalse(e.receive(complete(q)))
        e.receive(complete(r["requests"][0]))
        self.assertEqual(e.run()["accepted"][0]["version"], 3)

    def test_on_insufficient_new_evidence_try_a_different_candidate_without_retry_loop(self):
        s = local()
        e = engine(external_first=True, trials=0)
        e.add("one", LDR)
        e.add("kart", s.ldr, s.text)
        a, b = e.run()["requests"]
        e.receive(complete(a, retention="UNKNOWN"))
        e.receive(complete(b, rotation="FAIL"))
        r = e.run()
        self.assertEqual(r["status"], "STOPPED")
        self.assertFalse(r["requests"])
        self.assertEqual(r["candidates"][0]["outcome"], "INCOMPLETE")
        self.assertEqual(r["used"]["checks"], 2)

    def test_inconsistent_history_or_canceled_old_selection_rejected(self):
        from pipeline.controller import Engine

        e = engine(external_first=True)
        c, _ = e.add("first", LDR)
        (old,) = e.run()["requests"]
        e.receive(complete(old, retention="UNKNOWN"))
        e.recheck(c, "new physical test")
        (new,) = e.run()["requests"]
        state = e.snapshot()
        state["pool"]["candidates"][c]["versions"]["1"]["active_request_id"] = old["request_id"]
        with self.assertRaises(ValueError):
            Engine.restore(state)
        self.assertTrue(e.receive(complete(new)))
        self.assertEqual(e.run()["accepted"][0]["request_id"], new["request_id"])

    def test_history_from_previous_experiments_is_scoped_and_seeds_are_not_replayed(self):
        from decision.mechanical_probes import _decode, retyre

        s = partially_repaired()
        new = _decode(retyre(s.tree, {12: "50951", 14: "50951"}))[0]
        trials = []
        for seed in (70, 71):
            sampler = Fake(
                {"continuation": "".join(new.splitlines(True)[23:]), "truncated": False, "tokens": 110}
            )
            e = engine(sampler, trials=0, rollbacks=1, seed=seed)
            e.add("kart", s.ldr, s.text)
            e.run()
            trials.append(e.snapshot())
        sampler = Fake({"continuation": "x", "truncated": True, "tokens": 640})
        e = engine(sampler, trials=0, rollbacks=1, seed=70)
        e.add("kart", s.ldr, s.text)
        for t in trials + trials:
            e.import_history(t)
        result = e.run()
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(len(result["reference"]), 2)
        self.assertEqual(result["used"]["tokens"], 640)
        self.assertEqual(result["generations"][0]["plan"]["reason"], "ranked")
        self.assertEqual(sampler.calls[0][-1], 72)
        trials[0]["engine"]["history"][0]["progress"] = 0
        with self.assertRaises(ValueError):
            engine().import_history(trials[0])

    def test_recheck_cannot_deliver_when_there_is_a_known_missing_required_item(self):
        e = engine(external_first=True)
        cid, _ = e.add("model", LDR)
        (q,) = e.run()["requests"]
        e.receive(complete(q, retention="UNKNOWN"))
        e.run()
        e.recheck(cid, "new depth reading")
        (q2,) = e.run()["requests"]
        e.receive(complete(q2, stability="UNKNOWN"))
        self.assertEqual(e.run()["accepted"], [])
        with self.assertRaises(ValueError):
            e.recheck(cid, "new depth reading")

    def test_pending_request_should_not_hide_eligible_or_block_close(self):
        e = engine(external_first=True)
        e.add("first", LDR)
        e.add("second", "0 extra\n" + LDR)
        a, b = e.run()["requests"]
        e.receive(complete(b))
        self.assertEqual(e.run()["accepted"][0]["candidate_id"], "C02")
        self.assertFalse(e.receive(complete(a)))
        self.assertEqual(e.run()["requests"], [])

    def test_no_partial_and_await_returns_idempotently(self):
        e = engine()
        cid, _ = e.add("axles", LDR)
        result = e.run()
        self.assertEqual(result["status"], "WAITING")
        self.assertEqual(result["accepted"], [])
        self.assertEqual(result["candidates"][0]["outcome"], "INCOMPLETE")
        self.assertEqual(result["candidates"][0]["pending"], ["stability", "ground_contact", "straight_roll"])
        self.assertEqual(len(result["requests"]), 1)
        again = e.run()
        self.assertEqual(again["requests"], result["requests"])
        self.assertEqual(again["used"]["checks"], 2)
        q = result["requests"][0]
        self.assertTrue(
            e.receive(complete(q, stability="UNKNOWN", ground_contact="SKIPPED", straight_roll="SKIPPED"))
        )
        stopped = e.run()
        self.assertEqual(stopped["status"], "STOPPED")
        self.assertEqual(stopped["candidates"][0]["next_check"], "stability")
        self.assertEqual(e.run()["used"]["checks"], 2)
        self.assertEqual(stopped["accepted"], [])
        e.recheck(cid, "mass settings v2")
        updated = e.run()
        self.assertEqual(len(updated["requests"]), 1)
        self.assertEqual(updated["requests"][0]["version"], q["version"])
        self.assertFalse(e.receive(complete(q)))
        self.assertTrue(e.receive(complete(updated["requests"][0], body_color="FAIL")))
        self.assertEqual(e.run()["status"], "DELIVERED")

    def test_eligible_cancels_unneeded_work_and_late_reports(self):
        sampler = Fake()
        e = engine(sampler, rollbacks=1, resamples=1, external_first=True)
        e.add("a", LDR)
        e.add("b", "0 other\n" + LDR)
        e.add("c", "0 third\n" + LDR)
        results = e.run()
        q1, q2, q3 = results["requests"]
        self.assertTrue(e.receive(complete(q1, rotation="FAIL")))
        self.assertTrue(e.receive(complete(q2, appearance="FAIL")))
        r = e.run()
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual([x["candidate_id"] for x in r["accepted"]], ["C02"])
        self.assertEqual(r["requests"], [])
        self.assertFalse(e.receive(complete(q3)))
        self.assertFalse(sampler.calls)
        self.assertEqual(r["used"]["trials"], 0)
        self.assertEqual(r["events"][-1]["action"], "STOP")

    def test_complete_reports_arriving_together_use_preferences_and_goal(self):
        e = engine(external_first=True, target=2)
        for name in ("1", "2", "3"):
            e.add(name, "0 " + name + "\n" + LDR)
        a, b, c = e.run()["requests"]
        e.receive(complete(a, appearance="FAIL"))
        e.receive(complete(b))
        e.receive(complete(c, appearance="FAIL", body_color="FAIL"))
        r = e.run()
        self.assertEqual([x["candidate_id"] for x in r["accepted"]], ["C02", "C01"])
        self.assertEqual(r["status"], "DELIVERED")
        self.assertEqual(r["accepted"][0]["preferences"], {"body_color": "PASS", "appearance": "PASS"})

    def test_deadline_tokens_and_check_limit_are_independent(self):
        e = engine(tokens=0, checks=1)
        e.add("first", LDR)
        r = e.run()
        self.assertEqual((r["status"], r["reason"]), ("STOPPED", "CHECK_BUDGET"))
        self.assertEqual(r["used"]["checks"], 1)
        self.assertEqual(r["accepted"], [])
        e = engine(seconds=0)
        e.add("first", LDR)
        r = e.run()
        self.assertEqual((r["reason"], r["used"]["checks"]), ("TIME_BUDGET", 0))
        e = engine(external_first=True)
        e.add("first", LDR)
        (q,) = e.run()["requests"]
        e.receive(complete(q))
        e.state["used"]["seconds"] = 1e7
        self.assertEqual(e.run()["status"], "DELIVERED")

    def test_existing_candidate_before_expensive_repair(self):
        sampler = Fake()
        e = engine(sampler, resamples=1, rollbacks=1)
        s = local()
        e.add("kart", s.ldr, s.text)
        e.add("other", LDR)
        result = e.run()
        self.assertEqual(result["status"], "WAITING")
        self.assertEqual(result["used"]["trials"], 0)
        self.assertEqual(result["requests"][0]["candidate_id"], "C02")
        self.assertIn("SWITCH", [x["action"] for x in result["events"]])
        self.assertEqual(sampler.calls, [])

    def test_ldr_only_and_limited_search(self):
        s = local()
        e = engine(rollbacks=1)
        e.add("plain", s.ldr)
        result = e.run()
        self.assertEqual(result["status"], "STOPPED")
        self.assertEqual(result["candidates"][0]["outcome"], "FAILED")
        self.assertEqual(result["used"]["trials"], 0)
        self.assertIn("REJECT", [x["action"] for x in result["events"]])
        e = engine(trials=2)
        e.add("kart", s.ldr, s.text)
        result = e.run()
        self.assertEqual(result["used"]["trials"], 2)
        self.assertFalse(result["searches"][0]["complete"])
        self.assertEqual(result["reason"], "TRIAL_BUDGET")

    def test_original_rollback_target_kept_and_truncation_costs_count(self):
        from decision.mechanical_probes import _decode, retyre

        s = partially_repaired()
        new = _decode(retyre(s.tree, {12: "50951", 14: "50951"}))[0]
        sampler = Fake(
            {"continuation": "x", "truncated": True, "tokens": 640},
            {"continuation": "".join(new.splitlines(True)[21:]), "truncated": False, "tokens": 96},
        )
        e = engine(sampler, trials=0, rollbacks=2, tokens=1280)
        e.add("kart", s.ldr, s.text)
        result = e.run()
        self.assertEqual(result["used"]["tokens"], 736)
        self.assertEqual(result["used"]["rollbacks"], 2)
        self.assertEqual([x["progress"] for x in e.state["history"]], [0, 1])
        self.assertEqual([x["keep"] for x in e.state["history"]], [12, 11])
        self.assertEqual([len(c[1].splitlines()) for c in sampler.calls], [23, 21])
        (q,) = result["requests"]
        self.assertEqual(q["version"], 2)
        self.assertEqual(result["accepted"], [])
        self.assertEqual(e.pool.current("C01")["parent_version"], 1)
        self.assertEqual(result["status"], "WAITING")

    def test_fresh_after_exhaustion_no_retry_on_missing_evidence(self):
        sampler = Fake({"continuation": TRUCK, "truncated": False, "tokens": 212})
        e = engine(sampler, trials=0, resamples=1)
        e.add("unrepairable", local().ldr)
        result = e.run()
        self.assertEqual(sampler.calls[0][1], "")
        self.assertEqual(result["used"]["resamples"], 1)
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["status"], "STOPPED")
        self.assertIn("RESAMPLE", [x["action"] for x in result["events"]])
        sampler = Fake()
        e = engine(sampler, resamples=1, tokens=639)
        self.assertEqual(e.run()["reason"], "TOKEN_BUDGET")
        self.assertEqual(sampler.calls, [])

    def test_restored_state_defends_against_forged_and_stale_classification(self):
        from pipeline.controller import Engine

        e = engine(external_first=True)
        e.add("one", LDR)
        (q,) = e.run()["requests"]
        snapshot = json.loads(json.dumps(e.snapshot()))
        v = snapshot["pool"]["candidates"]["C01"]["versions"]["1"]
        v["requests"][q["request_id"]]["classification"] = {"outcome": "ELIGIBLE"}
        loaded = Engine.restore(snapshot)
        self.assertEqual(loaded.run()["accepted"], [])
        self.assertTrue(loaded.receive(complete(q)))
        self.assertEqual(loaded.run()["status"], "DELIVERED")
        v["ldr"] = "different"
        with self.assertRaises(ValueError):
            Engine.restore(snapshot)
