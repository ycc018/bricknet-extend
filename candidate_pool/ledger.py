"""One task, one immutable model per version, one active request per version."""

import re
from copy import deepcopy
from hashlib import sha256

from decision.contract import (
    IDENTITY,
    report_diagnosis,
    request,
    require,
    stage_summary,
    validate_preferences,
)


def digest(ldr):
    return sha256(ldr.encode("utf-8")).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _part_count(ldr):
    return sum(line.split(maxsplit=1)[:1] == ["1"] for line in ldr.splitlines())


def _recheck(previous, evidence):
    require(
        previous and previous["classification"]["outcome"] == "INCOMPLETE" and _text(evidence),
        "补检需要先前的未决报告和新依据",
    )
    return {
        "previous_request_id": previous["request"]["request_id"],
        "pending": list(previous["classification"]["pending"]),
        "evidence": evidence,
    }


def _version(cid, v, parent, ldr, sequence, action):
    require(_text(ldr), "装配内容为空")
    require(sequence is None or _text(sequence), "生成序列为空")
    return {
        "version": v,
        "parent_version": parent,
        "action": action,
        "model_path": f"{cid}/v{v}/model.ldr",
        "ldr": ldr,
        "sha256": digest(ldr),
        "sequence": sequence,
        "local": None,
        "active_request_id": None,
        "requests": {},
    }


class Pool:
    def __init__(self, task_id, prompt, *, preferences=None):
        require(_text(task_id) and re.fullmatch(r"[A-Za-z0-9_-]{1,72}", task_id), "任务编号")
        require(_text(prompt), "任务缺少描述")
        self.state = {"task_id": task_id, "prompt": prompt, "candidates": {}, "serial": 0, "ignored": []}
        if preferences is not None:
            validate_preferences(preferences)
            self.state["preferences"] = deepcopy(preferences)

    @property
    def candidates(self):
        return self.state["candidates"]

    def find(self, ldr):
        fingerprint = digest(ldr)
        for cid, car in self.candidates.items():
            for model in car["versions"].values():
                if model["sha256"] == fingerprint:
                    return cid, model["version"]
        return None

    def register(self, source, ldr, sequence=None):
        """Deduplication retains colour and records every sampling source."""
        require(_text(source), "缺少来源")
        old = self.find(ldr)
        if old:
            cid, v = old
            model = self._model(cid, v)
            if model["sequence"] is None and _text(sequence):
                model["sequence"] = sequence
            self.candidates[cid]["sources"].append({"source": source, "version": v})
            return old
        cid = f"C{len(self.candidates) + 1:02d}"
        model = _version(cid, 1, None, ldr, sequence, "ORIGINAL")
        self.candidates[cid] = {
            "current_version": 1,
            "versions": {"1": model},
            "sources": [{"source": source, "version": 1}],
        }
        return cid, 1

    def _model(self, cid, v=None):
        require(cid in self.candidates, "未知候选")
        car = self.candidates[cid]
        if v is None:
            v = car["current_version"]
        require(type(v) is int and str(v) in car["versions"], "未知模型版本")
        return car["versions"][str(v)]

    def revise(self, cid, parent_version, ldr, sequence, action, *, activate=True):
        self._model(cid, parent_version)
        require(action in ("LOCAL_REPAIR", "ROLLBACK"), "无效修改来源")
        require(not self.find(ldr), "已有相同装配")
        car = self.candidates[cid]
        v = len(car["versions"]) + 1
        car["versions"][str(v)] = _version(cid, v, parent_version, ldr, sequence, action)
        if activate:
            self.select(cid, v)
        return v

    def select(self, cid, v):
        self._model(cid, v)
        old = self._model(cid)
        if old["version"] != v:
            self.cancel(cid)
            self.candidates[cid]["current_version"] = v

    def record_local(self, cid, v, native):
        row = self._model(cid, v)
        require(row["local"] is None, "已验证的版本不能覆盖")
        row["local"] = {"report": deepcopy(native), "classification": stage_summary(native)}

    def cancel(self, cid):
        model = self._model(cid)
        rid = model["active_request_id"]
        if rid and model["requests"][rid]["report"] is None:
            model["requests"][rid]["cancelled"] = True
            model["active_request_id"] = None
            return rid
        return None

    def issue(self, cid, *, evidence=None):
        model = self._model(cid)
        if evidence is not None:
            require(_text(evidence), "补检需要新依据")
            evidence = evidence.strip()
        requests = model["requests"]
        if model["active_request_id"]:
            require(requests[model["active_request_id"]]["report"] is not None, "报告尚未返回")
        if any(x["report"] is not None for x in requests.values()):
            require(
                evidence and all(x["evidence"] != evidence for x in requests.values()), "补检需要不同的新依据"
            )
        note = _recheck(requests.get(model["active_request_id"]), evidence) if evidence else None
        self.state["serial"] += 1
        rid = f"{self.state['task_id']}-R{self.state['serial']:04d}"
        q = request(
            cid,
            model["version"],
            rid,
            model["model_path"],
            self.state["prompt"],
            preferences=self.state.get("preferences"),
        )
        if note:
            q["recheck"] = note
        requests[rid] = {
            "request": q,
            "report": None,
            "evidence": evidence,
            "classification": None,
            "cancelled": False,
        }
        model["active_request_id"] = rid
        return deepcopy(q)

    def receive(self, report):
        require(isinstance(report, dict) and isinstance(report.get("candidate_id"), str), "无效报告标识")
        cid = report["candidate_id"]
        model = self._model(cid) if cid in self.candidates else None
        entry = model["requests"].get(model["active_request_id"]) if model else None
        if (
            not entry
            or entry["report"] is not None
            or any(report.get(k) != entry["request"][k] for k in IDENTITY)
        ):
            self.state["ignored"].append({k: report.get(k) for k in IDENTITY})
            return False
        diag = report_diagnosis(entry["request"], report, count=_part_count(model["ldr"]))
        entry.update(report=deepcopy(report), **diag)
        return True

    def current(self, cid):
        model = deepcopy(self._model(cid))
        active = model["requests"].get(model["active_request_id"])
        model.update(active or {"request": None, "report": None, "classification": None})
        return model

    @classmethod
    def restore(cls, state):
        """Check pointers and content, and recompute all derived decisions on reload."""
        pool = cls(state["task_id"], state["prompt"], preferences=state.get("preferences"))
        pool.state = deepcopy(state)
        ids = set()
        for i, (cid, car) in enumerate(pool.candidates.items(), 1):
            require(cid == f"C{i:02d}", "候选编号错位")
            pool._model(cid)
            for v in range(1, len(car["versions"]) + 1):
                row = pool._model(cid, v)
                parent = row["parent_version"]
                require(
                    (parent is None if v == 1 else type(parent) is int and 1 <= parent < v), "来源版本无效"
                )
                require(
                    row["version"] == v
                    and row["model_path"] == f"{cid}/v{v}/model.ldr"
                    and digest(row["ldr"]) == row["sha256"],
                    "模型快照损坏",
                )
                if row["local"] is not None:
                    row["local"]["classification"] = stage_summary(row["local"]["report"])
                active = row["active_request_id"]
                if row["requests"]:
                    last = max(row["requests"], key=lambda r: int(r.rsplit("-R", 1)[-1]))
                    require(
                        active == (None if row["requests"][last]["cancelled"] else last),
                        "当前有效请求并非最后一次请求",
                    )
                if active is not None:
                    require(
                        active in row["requests"] and not row["requests"][active]["cancelled"], "请求指针无效"
                    )
                previous = None
                for rid in sorted(row["requests"], key=lambda r: int(r.rsplit("-R", 1)[-1])):
                    entry = row["requests"][rid]
                    require(
                        entry["report"] is not None
                        or entry["cancelled"]
                        or (active == rid and car["current_version"] == v),
                        "历史中存在未关闭请求",
                    )
                    expected = request(
                        cid, v, rid, row["model_path"], state["prompt"], preferences=state.get("preferences")
                    )
                    if "recheck" in entry["request"]:
                        expected["recheck"] = _recheck(previous, entry["evidence"])
                    require(entry["request"] == expected and rid not in ids, "请求已损坏")
                    ids.add(rid)
                    if entry["report"] is not None:
                        entry.update(
                            report_diagnosis(expected, entry["report"], count=_part_count(row["ldr"]))
                        )
                        previous = entry
                    else:
                        entry["classification"] = None
        require(
            ids == {f"{state['task_id']}-R{i:04d}" for i in range(1, len(ids) + 1)}
            and state["serial"] == len(ids),
            "请求编号不一致",
        )
        return pool
