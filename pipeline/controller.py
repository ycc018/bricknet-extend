"""Synchronous two-loop runner. External reports can arrive across invocations."""

from copy import deepcopy
from dataclasses import asdict, dataclass
from math import isfinite
from time import monotonic

from candidate_pool.ledger import Pool
from decision import policy
from decision.contract import FULL_SCOPES, require
from generators import CAP, FULL_CAP, Generator, full_cap


@dataclass(frozen=True)
class Limits:
    target: int = 1
    seconds: float = 900
    checks: int = 250
    trials: int = 500
    rollbacks: int = 0
    resamples: int = 0
    tokens: int | None = None
    seed: int = 7201
    external_first: bool = False
    mechanical: bool = False
    paint: bool = False
    keep_tyres: bool = False
    min_studs: bool = False
    protected: tuple = ()
    removable: tuple = ()
    objective: str = "per_token"
    initial: int = 0
    prefer_visual: bool = False

    def __post_init__(self):
        for key in ("checks", "trials", "initial", "rollbacks", "resamples", "seed", "target"):
            value = getattr(self, key)
            require(type(value) is int and value >= (key == "target"), "预算无效 " + key)
        if self.tokens is None:
            reserve = FULL_CAP * (self.initial + self.resamples) + CAP * self.rollbacks
            object.__setattr__(self, "tokens", max(2560, reserve))
        require(type(self.tokens) is int and self.tokens >= 0, "预算无效 tokens")
        require(
            type(self.seconds) in (int, float) and isfinite(self.seconds) and self.seconds >= 0,
            "时间预算无效",
        )
        require(self.seed + self.initial + self.rollbacks + self.resamples < 2**63, "种子越界")
        require(self.objective in ("per_token", "one_try"), "收益目标")
        require(type(self.prefer_visual) is bool and (not self.prefer_visual or self.external_first),
                "外观补采样需要综合验证")
        for flag in (self.keep_tyres, self.min_studs, self.external_first, self.mechanical, self.paint):
            require(type(flag) is bool, "开关无效")
        require(
            all(type(x) is int and x >= 0 for ids in (self.protected, self.removable) for x in ids)
            and not set(self.protected).intersection(self.removable),
            "零件权限冲突或无效",
        )
        require(
            not (self.protected or self.removable or self.min_studs or self.keep_tyres)
            or not (self.rollbacks or self.resamples or self.initial and (self.protected or self.removable)),
            "受保护的装配仅允许可约束的局部编辑",
        )


class Engine:
    def __init__(self, task_id, prompt, *, limits=None, sampler: Generator | None = None, preferences=None):
        self.pool = Pool(task_id, prompt, preferences=preferences)
        self.limits = limits or Limits()
        self.sampler = sampler
        self.state = {
            "limits": asdict(self.limits),
            "events": [],
            "searches": [],
            "history": [],
            "reference": [],
            "generations": [],
            "alternatives": {},
            "rejected": [],
            "explored": [],
            "invalid": [],
            "accepted": [],
            "used": {
                "seconds": 0,
                "trials": 0,
                "checks": 0,
                "tokens": 0,
                "initial": 0,
                "rollbacks": 0,
                "resamples": 0,
            },
            "status": "NEW",
            "reason": None,
            "active": None,
            "generator_error": None,
        }
        self._start = None
        self.on_event = None

    @property
    def used(self):
        return self.state["used"]

    def _event(self, action, cid=None, **data):
        if cid:
            data.update(candidate_id=cid, version=self.pool.candidates[cid]["current_version"])
        event = dict(action=action, **data)
        self.state["events"].append(event)
        if self.on_event:
            self.on_event(deepcopy(event))

    def add(self, source, ldr, sequence=None):
        require(self.state["status"] != "DELIVERED", "已完成的任务不能再添加装配")
        if (self.limits.protected or self.limits.removable) and self.pool.candidates:
            require(self.pool.find(ldr), "零件编号只适用于单辆车")
        if sequence is not None:
            from decision.repairability import RepairStudy

            s = RepairStudy(sequence)
            require(s.ldr == ldr, "装配和生成序列不匹配")
            sequence = s.text
        return self.pool.register(source, ldr, sequence)

    def import_history(self, snapshot):
        """Carry over only real per-draw observations. Never carry over a decision or spent budget."""
        from decision.gain import Batch
        from decision.generation import plan, progress

        previous = Engine.restore(snapshot)
        old = previous.state
        known = {
            (x["context"], x["keep"], x["seed"]): x for x in self.state["reference"] + self.state["history"]
        }
        draws = {r["seed"]: r for r in old["generations"] if r["action"] == "ROLLBACK"}
        for item in old["history"]:
            batch = Batch(**item)
            row = draws.get(batch.seed)
            require(
                row and row["tokens"] == batch.tokens and batch.attempts == 1 and batch.cap == CAP,
                "历史缺少对应的真实续写",
            )
            cid, v = row["candidate_id"], row["parent_version"]
            original = previous.pool.candidates[cid]["versions"][str(v)]
            current = dict(original, report=None, classification=None)
            if original["active_request_id"]:
                current.update(original["requests"][original["active_request_id"]])
            info = plan(current, previous.pool.state["prompt"], row["generator"], [], CAP)
            require(
                info.get("context") == batch.context == row["plan"]["context"]
                and batch.keep == row["plan"]["keep"]
                and batch.keep in info["keeps"]
                and batch.keep <= info["max_keep"],
                "历史来源或切点不匹配",
            )
            hit = False
            if row.get("version") and not row.get("error"):
                child = previous.pool.candidates[cid]["versions"][str(row["version"])]
                require(
                    child["parent_version"] == v and child["action"] == "ROLLBACK", "续写结果与父版本不符"
                )
                hit = progress(current, child["local"]["report"])
            require(batch.progress == int(hit), "续写复验结论不符")
            key = (batch.context, batch.keep, batch.seed)
            if key in known:
                require(known[key] == item, "同一历史出现相互矛盾的结果")
            else:
                known[key] = item
                self.state["reference"].append(deepcopy(item))

    def _elapsed(self):
        return self.used["seconds"] + (0 if self._start is None else monotonic() - self._start)

    def expired(self):
        return self._elapsed() >= self.limits.seconds

    def _check(self):
        if self.expired() or self.used["checks"] >= self.limits.checks:
            return False
        self.used["checks"] += 1
        return True

    def _switch(self, cid):
        if self.state["active"] != cid:
            if self.state["active"] is not None:
                self._event("SWITCH", cid, previous=self.state["active"])
            self.state["active"] = cid

    def _local(self, cid):
        from repair.search import describe
        from verifier import verify

        model = self.pool.current(cid)
        self._switch(cid)
        if not self._check():
            return False
        report = verify(model["ldr"], required_wheels=4)
        self.pool.record_local(cid, model["version"], report)
        self._event("VERIFY", cid, scope="stage_one", status=report["status"], diagnosis=describe(report))
        return True

    def _issue(self, cid, evidence=None):
        if self.expired() or self.used["checks"] >= self.limits.checks:
            return False
        q = self.pool.issue(cid, evidence=evidence)
        self.used["checks"] += 1
        self._event(
            "RECHECK" if evidence else "VERIFY",
            cid,
            scope="v" + q["schema_version"],
            request_id=q["request_id"],
            evidence=evidence,
        )
        return True

    def receive(self, report):
        if not self.pool.receive(report):
            return False
        cid = report["candidate_id"]
        current = self.pool.current(cid)
        self._event(
            "REPORT",
            cid,
            request_id=report["request_id"],
            findings=current["findings"],
            uncertainties=current["uncertainties"],
            outcome=current["classification"]["outcome"],
        )
        return True

    def recheck(self, cid, evidence):
        model = self.pool.current(cid)
        require(
            self.state["status"] != "DELIVERED"
            and model.get("classification")
            and model["classification"]["outcome"] == "INCOMPLETE",
            "只能为缺少证据的已回报版本补检",
        )
        require(isinstance(evidence, str) and evidence.strip(), "补检需提供新依据")
        require(self._issue(cid, evidence), "没有补检预算")
        self.state.update(status="ACTIVE", reason=None)

    def _repair(self, cid, model, *, contenders=1):
        from repair.search import search

        v = model["version"]
        limits = self.limits
        remaining = limits.trials - self.used["trials"]
        room = max(1, remaining // contenders) if remaining else 0
        if room <= 0 or not model["sequence"] or model["action"] != "ORIGINAL":
            return False
        if [cid, v] in self.state["explored"]:
            return False
        external = model["report"] is not None
        if external and not any(
            x["category"] in ("A3", "A4", "C3") and len(x["parts"]) == 2 for x in model["findings"]
        ):
            return False
        self._switch(cid)
        self.state["explored"].append([cid, v])
        result = search(
            model["sequence"],
            budget=room,
            protected=limits.protected,
            removable=limits.removable,
            keep_tyres=limits.keep_tyres,
            min_studs=limits.min_studs,
            expired=self.expired,
            reserve_check=self._check,
            baseline=(model["ldr"], model["local"]["report"]),
            external_findings=model["findings"] if external else None,
        )
        self.used["trials"] += len(result.trials)
        trace = dict(
            candidate_id=cid, parent_version=v, source_request=model["active_request_id"],
            allocated=room, contenders=contenders, **result.summary()
        )
        self.state["searches"].append(trace)
        versions = []
        # The preferred design, original-tyre design and smallest edit are tried
        # first. Their siblings all derive from the same untouched parent.
        first = list(result.shortlist())
        priority = {x.metrics["trial"] for x in first}
        for s in first + [x for x in result.solutions if x.metrics["trial"] not in priority]:
            if self.pool.find(s.ldr):
                continue
            new = self.pool.revise(cid, v, s.ldr, s.text, "LOCAL_REPAIR", activate=False)
            self.pool.record_local(cid, new, s.report)
            s.metrics["version"] = new
            versions.append(new)
        self._event(
            "LOCAL_REPAIR",
            cid,
            trials=len(result.trials),
            complete=result.complete,
            stop_reason=result.stop_reason,
            variants=len(versions),
            picks=trace["picks"],
        )
        if not versions:
            return False
        self.pool.select(cid, versions[0])
        self.state["alternatives"][cid] = versions[1:]
        return True

    def _draw_cap(self, kind):
        return CAP if kind == "rollbacks" else full_cap(self.sampler)

    def _can_draw(self, kind):
        return (
            self.sampler is not None
            and (kind != "rollbacks" or getattr(self.sampler, "supports_prefix", True))
            and not self.state["generator_error"]
            and self.used[kind] < getattr(self.limits, kind)
            and self.limits.tokens - self.used["tokens"] >= self._draw_cap(kind)
            and self.used["checks"] < self.limits.checks
            and not self.expired()
        )

    def _draw(self, cid=None, *, initial=False):
        """Exactly one attempt. Every sampled suffix is charged, even if unusable."""
        from decision import generation
        from decision.gain import Batch
        from verifier import verify

        prompt = self.pool.state["prompt"]
        model = self.pool.current(cid) if cid else None
        if initial:
            action, counter = "GENERATE", "initial"
        elif cid:
            action, counter = "ROLLBACK", "rollbacks"
        else:
            action, counter = "RESAMPLE", "resamples"
        seed = self.limits.seed
        used_seeds = {x["seed"] for x in self.state["generations"]}
        history = self.state["reference"] + self.state["history"]
        plan = {}
        if cid:
            plan = generation.plan(
                model,
                prompt,
                self.sampler.identity,
                history,
                self.limits.tokens - self.used["tokens"],
                objective=self.limits.objective,
                sampler=self.sampler,
            )
            if not plan["keep"]:
                self._event("NO_ROLLBACK", cid, reason=plan["reason"])
                return False
            used_seeds.update(x["seed"] for x in history if x["context"] == plan["context"])
        while seed in used_seeds:
            seed += 1
        if not self._can_draw(counter):
            return False
        row = {
            "action": action,
            "seed": seed,
            "candidate_id": cid,
            "parent_version": model["version"] if cid else None,
            "plan": plan,
            "generator": self.sampler.identity,
            "cap": self._draw_cap(counter),
        }
        self.state["generations"].append(row)
        self._event(action, cid, seed=seed, keep=plan.get("keep"), basis=plan.get("reason"))
        self.used[counter] += 1
        try:
            raw = self.sampler(prompt, plan.get("prefix", ""), seed)
            parsed = generation.decode(
                raw, model["sequence"] if cid else None, plan.get("keep", 0), cap=row["cap"]
            )
        except Exception as exc:
            # Third-party adapters can raise arbitrary exceptions. Persist the failed attempt.
            self.state["generator_error"] = row["error"] = f"{type(exc).__name__}: {exc}"
            return False
        self.used["tokens"] += raw["tokens"]
        row.update(tokens=raw["tokens"], truncated=raw["truncated"])
        generator_name = self.state.get("generator", {}).get("name")
        if generator_name in ("builder", "hybrid", "guided") and raw.get("design"):
            row["design"] = dict(raw["design"])
        if generator_name in ("hybrid", "guided") and raw.get("body"):
            row["body"] = dict(raw["body"])
        if "continuation" in raw:
            row["continuation"] = raw["continuation"]
        elif "ldr" in raw:
            row["format"] = "ldr"
        if "error" in parsed:
            row.update(parsed)
        elif self.pool.find(parsed["ldr"]):
            row.update(error="DUPLICATE", duplicate=self.pool.find(parsed["ldr"]))
        else:
            if cid:
                new = self.pool.revise(
                    cid, model["version"], parsed["ldr"], parsed["text"], "ROLLBACK", activate=False
                )
                child = cid
            else:
                child, new = self.add(f"sample-{seed}", parsed["ldr"], parsed["text"])
            row.update(child_id=child, version=new)
            if not cid and self.limits.external_first:
                return True  # Issue a full request for the batch before choosing any repair.
            if self._check():
                report = verify(parsed["ldr"], required_wheels=4)
                self.pool.record_local(child, new, report)
                row["status"] = report["status"]
                self._event("VERIFY", child, scope="stage_one", checked_version=new, status=report["status"])
                if cid and generation.progress(model, report):
                    self.pool.select(cid, new)
                    row["progress"] = True
            else:
                row["error"] = "UNVERIFIED"
        if cid and row.get("error") != "UNVERIFIED":
            batch = Batch(
                plan["context"], CAP, plan["keep"], seed, 1, int(row.get("progress", False)), raw["tokens"]
            )
            self.state["history"].append(asdict(batch))
        return True

    def _finish(self, status, reason):
        cancelled = []
        if status != "WAITING":
            for cid in self.pool.candidates:
                rid = self.pool.cancel(cid)
                if rid:
                    cancelled.append(rid)
        if (self.state["status"], self.state["reason"]) != (status, reason):
            self._event("WAIT" if status == "WAITING" else "STOP", reason=reason, cancelled=cancelled)
        self.state.update(status=status, reason=reason)

    def _first_pass(self, rows):
        for row in rows:
            cid = row["candidate_id"]
            if row["awaiting"] or row["scope"] in FULL_SCOPES:
                continue
            if row["scope"] is None and not self.limits.external_first:
                if not self._local(cid):
                    return
                model = self.pool.current(cid)
                if model["local"]["classification"]["outcome"] == "FAILED":
                    continue
            elif row["outcome"] == "FAILED":
                continue
            if not self._issue(cid):
                return

    def _submit_edit(self, cid, model, proposed):
        if self.expired() or self.pool.find(proposed.ldr):
            return False
        self._switch(cid)
        v = model["version"]
        new = self.pool.revise(cid, v, proposed.ldr, None, "LOCAL_REPAIR")
        self.used["trials"] += 1
        self.state.setdefault("edits", []).append(dict(
            action=proposed.action, candidate_id=cid, parent_version=v, version=new,
            source_request=model["active_request_id"], source_sha256=model["sha256"], **proposed.details,
        ))
        self._event("MECHANICAL_EDIT", cid, operation=proposed.action, parent_version=v)
        if not self._issue(cid):
            self.pool.select(cid, v)
            self._event("REVERT_EDIT", cid, rejected_version=new)
            return False
        return True

    def _paint(self, selected):
        limits = self.limits
        if (not limits.paint or limits.protected or limits.removable or not selected
                or self.used["trials"] >= limits.trials or self.used["checks"] >= limits.checks
                or self.expired()):
            return False
        from repair.mechanical import match_paint, Proposal, should_color_seats

        target = (self.pool.state.get("preferences") or {}).get("body_color", {}).get("value")
        for row in selected:
            cid = row["candidate_id"]
            if row["preferences"].get("body_color") == "PASS" or not target:
                continue
            model = self.pool.current(cid)
            include_seats=should_color_seats(model,self.pool.state["prompt"],target)
            text, changed = match_paint(model["ldr"], target,include_seats=include_seats)
            if changed and self._submit_edit(cid, model, Proposal("PAINT_BODY", text,
                                                                dict(changed=changed, color=target,
                                                                     include_seats=include_seats))):
                return True
        return False

    def _mechanical(self, rows):
        """Only one pending edit at a time. It must receive an entirely fresh report."""
        limits = self.limits
        if (not limits.mechanical or limits.keep_tyres or limits.protected or limits.min_studs
                or limits.removable or self.used["trials"] >= limits.trials
                or self.used["checks"] >= limits.checks or self.expired()):
            return False
        from repair.chassis import exchange
        from repair.mechanical import Proposal, propose
        from .refit import _convert

        previous = self.state.get("edits", [])
        done = {(r["candidate_id"], r["parent_version"], r["action"]) for r in previous}
        refits = {r["candidate_id"] for r in policy.refit_candidates(rows, self.pool)}
        # Candidates one report away from delivery go before speculative searches.
        for row in sorted(rows, key=lambda r: r["candidate_id"] not in refits):
            cid, v = row["candidate_id"], row["version"]
            if row["scope"] not in FULL_SCOPES or row["awaiting"]:
                continue
            model = self.pool.current(cid)
            if cid in refits:
                try:
                    text, info = _convert(model, flat=True)
                except ValueError:
                    proposed = exchange(model)
                else:
                    proposed = Proposal("REFIT_AXLES", text, info)
            elif row["outcome"] == "FAILED":
                proposed = propose(model)
                if proposed is None and (not model["sequence"] or not policy.actionable(row)
                        or [cid, v] in self.state["explored"]):
                    proposed = exchange(model)
            elif row["outcome"] == "INCOMPLETE":
                proposed = exchange(model)
            else:
                continue
            if not proposed or (cid, v, proposed.action) in done or self.pool.find(proposed.ldr):
                continue
            if self._submit_edit(cid, model, proposed):
                return True
        return False

    def _revert_failed_edits(self, rows):
        # A poor edit must not hide a better original or its remaining alternatives.
        if not self.state.get("edits"):
            return False
        for row in rows:
            cid = row["candidate_id"]
            edit = next((e for e in reversed(self.state["edits"]) if e["candidate_id"] == cid
                         and e["version"] == row["version"]), None)
            if not edit:
                continue
            if row["scope"] not in FULL_SCOPES:
                if row["awaiting"] and self.expired():
                    self.pool.select(cid, edit["parent_version"])
                    self._event("REVERT_EDIT", cid, rejected_version=row["version"],reason="TIME_BUDGET")
                    return True
                continue
            if row["outcome"] == "ELIGIBLE" and (
                edit["action"] != "PAINT_BODY" or row["preferences"].get("body_color") == "PASS"
            ):
                continue
            old = self.pool.candidates[cid]["versions"][str(edit["parent_version"])]
            source = old["requests"][edit["source_request"]]["classification"]
            if (set(row["failed"]) <= set(source["failed"]) and
                    (len(row["failed"]), len(row["pending"])) <
                    (len(source["failed"]), len(source["pending"]))):
                continue
            self.pool.select(cid, edit["parent_version"])
            self._event("REVERT_EDIT", cid, rejected_version=row["version"])
            return True
        return False

    def _visual_retry(self, selected):
        """Try one extra draw for a measured mismatch, retaining all verified cars."""
        if not self.limits.prefer_visual or not self._can_draw("resamples"):
            return False
        for row in selected:
            report = self.pool.current(row["candidate_id"])["report"]
            reasons = [item["code"] for item in report["results"]
                       if item["check"] in ("appearance", "body_color")
                       and item["status"] in ("FAIL", "UNKNOWN")
                       and item["code"] in ("APPEARANCE_MISMATCH", "APPEARANCE_VIEW_CONFLICT",
                                            "BODY_COLOR_MISMATCH", "COLOR_VIEW_CONFLICT")]
            if not reasons:
                continue
            self._event("VISUAL_RETRY", row["candidate_id"], reasons=reasons)
            if not self._draw():
                return False
            draw = self.state["generations"][-1]
            draw["visual_retry"] = True
            if draw.get("child_id"):
                self._issue(draw["child_id"])
            return True
        return False

    def _cycle(self):
        while True:
            rows = policy.candidates(self.pool)
            if self._revert_failed_edits(rows):
                continue
            accepted = policy.select(rows, self.limits.target)
            if len(accepted) >= self.limits.target and not self.expired():
                pending = {(r["candidate_id"], r["version"]) for r in rows if r["awaiting"]}
                # A verified spare must not cancel the colour check we just requested for
                # the front runner. Other speculative work may still stop immediately.
                if pending and (self.limits.prefer_visual or any(
                    e["action"] == "PAINT_BODY" and (e["candidate_id"], e["version"]) in pending
                    for e in self.state.get("edits", [])
                )):
                    return self._finish("WAITING", "FULL_REPORT")
                if not pending and self._paint(accepted):
                    continue
            if len(accepted) >= self.limits.target and self._visual_retry(accepted):
                continue
            for entry in accepted:
                if entry not in self.state["accepted"]:
                    self._event("ACCEPT", entry["candidate_id"], request_id=entry["request_id"])
            self.state["accepted"] = accepted
            if len(accepted) >= self.limits.target:
                return self._finish("DELIVERED", "TARGET_REACHED")
            if self.expired():
                return self._finish("STOPPED", "TIME_BUDGET")
            self._first_pass(rows)
            rows = policy.candidates(self.pool)
            if self.expired():
                return self._finish("STOPPED", "TIME_BUDGET")
            if any(x["awaiting"] for x in rows):
                return self._finish("WAITING", "FULL_REPORT")
            if self.used["checks"] >= self.limits.checks:
                return self._finish("STOPPED", "CHECK_BUDGET")
            if self._mechanical(rows):
                continue
            # All existing candidates have been considered. Try an already screened
            # alternative before spending more search or sampling budget.
            failed = [
                r
                for r in rows
                if r["outcome"] == "FAILED"
                and [r["candidate_id"], r["version"]] not in self.state["rejected"]
            ]
            if failed:
                row = failed[0]
                cid = row["candidate_id"]
                self._switch(cid)
                model = self.pool.current(cid)
                queued = self.state["alternatives"].get(cid, [])
                if queued:
                    self.pool.select(cid, queued.pop(0))
                    self._event("SWITCH", cid, previous_version=row["version"])
                    continue
                local_budget = (
                    self.used["trials"] < self.limits.trials
                    and model["action"] == "ORIGINAL"
                    and [cid, row["version"]] not in self.state["explored"]
                )
                if (
                    policy.actionable(row)
                    and model["sequence"]
                    and (local_budget or self._can_draw("rollbacks"))
                ):
                    if not model["local"]:
                        if not self._local(cid):
                            continue
                        model = self.pool.current(cid)
                    contenders = sum(
                        policy.actionable(r) and bool(self.pool.current(r["candidate_id"])["sequence"])
                        and self.pool.current(r["candidate_id"])["action"] == "ORIGINAL"
                        and [r["candidate_id"], r["version"]] not in self.state["explored"]
                        for r in failed
                    )
                    if self._repair(cid, model, contenders=max(1, contenders)):
                        continue
                    if self._can_draw("rollbacks") and self._draw(cid):
                        continue
                self.state["rejected"].append([cid, row["version"]])
                self._event("REJECT", cid, failed=row["failed"], pending=row["pending"])
                continue
            if self._can_draw("resamples") and self._draw():
                continue
            if self.state["generator_error"] or (
                self.sampler is None
                and (
                    self.limits.initial > self.used["initial"]
                    or self.limits.resamples > self.used["resamples"]
                    or self.limits.rollbacks > self.used["rollbacks"]
                    and self.state["rejected"]
                )
            ):
                reason = "GENERATOR_UNAVAILABLE"
            elif self.expired():
                reason = "TIME_BUDGET"
            elif any(
                self.used[k] < getattr(self.limits, k)
                and self.limits.tokens - self.used["tokens"] < self._draw_cap(k)
                for k in ("initial", "resamples", "rollbacks")
                if k != "rollbacks" or self.state["rejected"]
            ):
                reason = "TOKEN_BUDGET"
            elif any(x["stop_reason"] == "TRIAL_BUDGET" for x in self.state["searches"]):
                reason = "TRIAL_BUDGET"
            elif any(r["outcome"] == "INCOMPLETE" for r in rows):
                reason = "EVIDENCE_INCOMPLETE"
            elif not rows and (self.state["invalid"] or self.state["generations"]):
                reason = "NO_VALID_CANDIDATE"
            else:
                reason = "NO_FEASIBLE_ACTION"
            return self._finish("STOPPED", reason)

    def run(self, *, checkpoint=None):
        # Finish the configured first batch before entering the decision loop.
        # Do not mix disk I/O time into the generation budget.
        while self._can_draw("initial"):
            self._start = monotonic()
            try:
                complete = self._draw(initial=True)
            finally:
                self.used["seconds"] = self._elapsed()
                self._start = None
            if not complete:
                break
            if checkpoint:
                self.state.update(status="ACTIVE", reason="INITIAL_SAMPLED")
                checkpoint(self)
        self._start = monotonic()
        try:
            self._cycle()
        finally:
            self.used["seconds"] = self._elapsed()
            self._start = None
        return self.result()

    def result(self):
        from decision.catalog import diagnostics
        from requirements_parser.details import inspect_details
        rows = policy.candidates(self.pool)
        # Keep derived display evidence out of policy rows and persisted selection identities.
        requested_details = {}
        for row in rows:
            cid = row["candidate_id"]
            details = inspect_details(self.pool.state["prompt"], self.pool.current(cid)["ldr"])
            if details:
                requested_details[cid] = details
        requests = [self.pool.current(r["candidate_id"])["request"] for r in rows if r["awaiting"]]
        # Rebuild short diagnostics from the matching immutable versions, including
        # old snapshots where only the raw reports were saved.
        reports = {}
        diagnoses = {}
        for car in self.pool.candidates.values():
            for version in car["versions"].values():
                for rid, entry in version["requests"].items():
                    report = entry["report"]
                    if report is None:
                        continue
                    diagnoses[rid] = diagnostics(entry["findings"], report)
                    details = {}
                    for item in report["results"]:
                        detail = {key: item[key] for key in ("status", "code", "reason")}
                        if item["check"] == "appearance" and item["evidence"]:
                            score = item["evidence"][0].get("score")
                            if type(score) in (int, float) and 0 <= score <= 1:
                                detail["score"] = score
                        if item["check"] == "body_color" and item["evidence"]:
                            share = item["evidence"][0].get("expected_share")
                            if type(share) in (int, float) and 0 <= share <= 1:
                                detail["expected_share"] = share
                        details[item["check"]] = detail
                    for key in report.get("unsupported", []):
                        details[key] = dict(status="UNKNOWN", code="UNSUPPORTED", reason="未支持此检查")
                    reports[rid] = details
        return dict(
            task_id=self.pool.state["task_id"],
            prompt=self.pool.state["prompt"],
            preferences=deepcopy(self.pool.state.get("preferences")),
            candidates=rows,
            review_candidates=policy.review_candidates(rows, self.pool, reports),
            requests=requests,
            diagnoses=diagnoses,
            reports=reports,
            **({"requested_details": requested_details} if requested_details else {}),
            **deepcopy(self.state),
        )

    def snapshot(self):
        return deepcopy({"format": 1, "pool": self.pool.state, "engine": self.state})

    @classmethod
    def restore(cls, snapshot, *, sampler=None):
        require(snapshot["format"] == 1, "快照格式无效")
        pool = Pool.restore(snapshot["pool"])
        state = deepcopy(snapshot["engine"])
        # Presentation data is derived from current reports and verified preview files only.
        state.pop("review_candidates", None)
        state.pop("review_preview", None)
        state.setdefault("reference", [])
        state["used"].setdefault("initial", 0)
        state["limits"].setdefault("initial", 0)
        for flag in ("protected", "removable"):
            if isinstance(state["limits"].get(flag), list):
                state["limits"][flag] = tuple(state["limits"][flag])
        e = cls(
            pool.state["task_id"], pool.state["prompt"], limits=Limits(**state["limits"]), sampler=sampler
        )
        e.pool, e.state = pool, state
        # Never promote the first successful report while the batch is still running.
        # Only restore already selected versions that still have a valid report.
        selected = {row["request_id"] for row in state["accepted"]}
        e.state["accepted"] = policy.select(
            [r for r in policy.candidates(pool) if r["request_id"] in selected], e.limits.target
        )
        return e
