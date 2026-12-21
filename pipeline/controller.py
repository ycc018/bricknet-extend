"""Synchronous two-loop runner. External reports can arrive across invocations."""

from copy import deepcopy
from dataclasses import asdict, dataclass
from math import isfinite
from time import monotonic

from candidate_pool.ledger import Pool
from decision import policy
from decision.contract import require

CAP = 640


@dataclass(frozen=True)
class Limits:
    target: int = 1
    seconds: float = 900
    checks: int = 250
    trials: int = 500
    rollbacks: int = 0
    resamples: int = 0
    tokens: int = 2560
    seed: int = 7201
    external_first: bool = False
    keep_tyres: bool = False
    min_studs: bool = False
    protected: tuple = ()
    removable: tuple = ()
    objective: str = "per_token"

    def __post_init__(self):
        for key in ("checks", "trials", "rollbacks", "resamples", "tokens", "seed", "target"):
            value = getattr(self, key)
            require(type(value) is int and value >= (key == "target"), "预算无效 " + key)
        require(
            type(self.seconds) in (int, float) and isfinite(self.seconds) and self.seconds >= 0, "时间预算无效"
        )
        require(self.seed + self.rollbacks + self.resamples < 2**63, "种子越界")
        require(self.objective in ("per_token", "one_try"), "收益目标")
        for flag in (self.keep_tyres, self.min_studs, self.external_first):
            require(type(flag) is bool, "开关无效")
        require(
            all(type(x) is int and x >= 0 for ids in (self.protected, self.removable) for x in ids)
            and not set(self.protected).intersection(self.removable),
            "零件权限冲突或无效",
        )
        require(
            not (self.protected or self.removable or self.min_studs or self.keep_tyres)
            or not (self.rollbacks or self.resamples),
            "受保护的装配仅允许可约束的局部编辑",
        )


class Engine:
    def __init__(self, task_id, prompt, *, limits=None, sampler=None):
        self.pool = Pool(task_id, prompt)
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
            "used": {"seconds": 0, "trials": 0, "checks": 0, "tokens": 0, "rollbacks": 0, "resamples": 0},
            "status": "NEW",
            "reason": None,
            "active": None,
            "generator_error": None,
        }
        self._start = None

    @property
    def used(self):
        return self.state["used"]

    def _event(self, action, cid=None, **data):
        if cid:
            data.update(candidate_id=cid, version=self.pool.candidates[cid]["current_version"])
        self.state["events"].append(dict(action=action, **data))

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
                require(child["parent_version"] == v and child["action"] == "ROLLBACK", "续写结果与父版本不符")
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
            scope="v0.2",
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

    def _repair(self, cid, model):
        from repair.search import search

        v = model["version"]
        limits = self.limits
        room = limits.trials - self.used["trials"]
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
            candidate_id=cid, parent_version=v, source_request=model["active_request_id"], **result.summary()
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

    def _can_draw(self, kind):
        return (
            self.sampler is not None
            and not self.state["generator_error"]
            and self.used[kind] < getattr(self.limits, kind)
            and self.limits.tokens - self.used["tokens"] >= CAP
            and self.used["checks"] < self.limits.checks
            and not self.expired()
        )

    def _draw(self, cid=None):
        """Exactly one attempt. Every sampled suffix is charged, even if unusable."""
        from decision import generation
        from decision.gain import Batch
        from verifier import verify

        prompt = self.pool.state["prompt"]
        model = self.pool.current(cid) if cid else None
        action, counter = ("ROLLBACK", "rollbacks") if cid else ("RESAMPLE", "resamples")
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
        }
        self.state["generations"].append(row)
        self._event(action, cid, seed=seed, keep=plan.get("keep"), basis=plan.get("reason"))
        self.used[counter] += 1
        try:
            raw = self.sampler(prompt, plan.get("prefix", ""), seed)
            parsed = generation.decode(raw, model["sequence"] if cid else None, plan.get("keep", 0))
        except (FileNotFoundError, ImportError, OSError, RuntimeError, ValueError) as exc:
            self.state["generator_error"] = row["error"] = str(exc)
            return False
        self.used["tokens"] += raw["tokens"]
        row.update(tokens=raw["tokens"], truncated=raw["truncated"], continuation=raw["continuation"])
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
            if row["awaiting"] or row["scope"] == "v0.2":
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

    def _cycle(self):
        while True:
            rows = policy.candidates(self.pool)
            accepted = policy.select(rows, self.limits.target)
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
            # All existing candidates have been considered. Try an already screened
            # alternative before spending more search or sampling budget.
            failed = [
                r
                for r in rows
                if r["outcome"] == "FAILED" and [r["candidate_id"], r["version"]] not in self.state["rejected"]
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
                    if self._repair(cid, model):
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
                    self.limits.resamples > self.used["resamples"]
                    or self.limits.rollbacks > self.used["rollbacks"]
                    and self.state["rejected"]
                )
            ):
                reason = "GENERATOR_UNAVAILABLE"
            elif self.expired():
                reason = "TIME_BUDGET"
            elif (
                self.used["resamples"] < self.limits.resamples
                or self.used["rollbacks"] < self.limits.rollbacks
                and self.state["rejected"]
            ) and (self.limits.tokens - self.used["tokens"] < CAP):
                reason = "TOKEN_BUDGET"
            elif any(x["stop_reason"] == "TRIAL_BUDGET" for x in self.state["searches"]):
                reason = "TRIAL_BUDGET"
            elif any(r["outcome"] == "INCOMPLETE" for r in rows):
                reason = "EVIDENCE_INCOMPLETE"
            else:
                reason = "NO_FEASIBLE_ACTION"
            return self._finish("STOPPED", reason)

    def run(self):
        self._start = monotonic()
        try:
            self._cycle()
        finally:
            self.used["seconds"] = self._elapsed()
            self._start = None
        return self.result()

    def result(self):
        rows = policy.candidates(self.pool)
        requests = [self.pool.current(r["candidate_id"])["request"] for r in rows if r["awaiting"]]
        return dict(
            task_id=self.pool.state["task_id"],
            prompt=self.pool.state["prompt"],
            candidates=rows,
            requests=requests,
            **deepcopy(self.state),
        )

    def snapshot(self):
        return deepcopy({"format": 1, "pool": self.pool.state, "engine": self.state})

    @classmethod
    def restore(cls, snapshot, *, sampler=None):
        require(snapshot["format"] == 1, "快照格式无效")
        pool = Pool.restore(snapshot["pool"])
        state = deepcopy(snapshot["engine"])
        state.setdefault("reference", [])
        e = cls(pool.state["task_id"], pool.state["prompt"], limits=Limits(**state["limits"]), sampler=sampler)
        e.pool, e.state = pool, state
        # Eligibility is always derived from the active report, never from a cached result.
        e.state["accepted"] = policy.select(policy.candidates(pool), e.limits.target)
        return e
