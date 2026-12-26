"""Pure selection rules. Reports determine eligibility. Actions determine effort."""

from .contract import FULL_SCOPES, REQUIRED

CLIP_REVIEW = "CLIP_RETENTION_UNVERIFIED"
PIN_REVIEW = "PIN_RETENTION_UNVERIFIED"


def next_check(pending):
    """A dependency hint for the external verifier. Every response is a full snapshot."""
    return next((name for name in REQUIRED if name in pending), None)


def classify(model):
    if model["report"] is not None:
        return model["classification"], "v" + model["report"]["schema_version"]
    if model["local"] is not None:
        return model["local"]["classification"], "stage_one"
    return {}, None


def candidates(pool):
    rows = []
    for cid in pool.candidates:
        model = pool.current(cid)
        decision, scope = classify(model)
        state = decision.get("outcome")
        pending = decision.get("pending", [])
        visual = {}
        if scope in FULL_SCOPES:
            for item in model["report"]["results"]:
                if item["check"] == "appearance" and item.get("evidence"):
                    score = item["evidence"][0].get("score")
                    if type(score) in (int, float) and 0 <= score <= 1:
                        visual["appearance_score"] = score
        rows.append(
            {
                "candidate_id": cid,
                "version": model["version"],
                "model_path": model["model_path"],
                "request_id": model["active_request_id"],
                "scope": scope,
                "outcome": state,
                "awaiting": model["request"] is not None and model["report"] is None,
                "failed": decision.get("failed", []),
                "pending": pending,
                "preferences": model.get("preferences", {}) if scope in FULL_SCOPES else {},
                "next_check": next_check(pending) if state == "INCOMPLETE" else None,
                **visual,
            }
        )
    return rows


def select(rows, target):
    # Stable choice within the fully verified set. Preferences cannot rescue a hard failure.
    eligible = [
        x
        for x in rows
        if x["scope"] in FULL_SCOPES
        and x["outcome"] == "ELIGIBLE"
        and not x["awaiting"]
        and not x["failed"]
        and not x["pending"]
    ]
    return sorted(
        eligible,
        key=lambda x: (
            -sum(s == "PASS" for s in x["preferences"].values()),
            sum(s == "FAIL" for s in x["preferences"].values()),
            -x.get("appearance_score", -1),
            x["candidate_id"],
        ),
    )[:target]


def _only_retention(report, code, module):
    """The verifier aggregates by first unknown. Inspect all wheels for other gaps."""
    checks = {item["check"]: item for item in report["results"]}
    retention = checks.get("retention", {})
    if retention.get("status") != "UNKNOWN" or retention.get("code") != code:
        return False
    if any(checks.get(k, {}).get("status") != "PASS" for k in REQUIRED if k != "retention"):
        return False
    wheels = checks["wheel_count"]["evidence"]
    if len(wheels) != 1 or wheels[0].get("observed") != 4 or len(wheels[0].get("part_ids", [])) != 4:
        return False
    remaining = set(wheels[0]["part_ids"])
    targets = set()
    has_gap = False
    for detail in retention["evidence"]:
        target = detail.get("target_id")
        if not isinstance(target, str) or not target.strip() or target.strip() in targets:
            return False
        targets.add(target.strip())
        if detail.get("status") == "UNKNOWN":
            if detail.get("code") != code or detail.get("module") != module:
                return False
            has_gap = True
        elif detail.get("status") != "PASS":
            return False
        ids = detail.get("wheel_ids")
        if not isinstance(ids, list) or not ids:
            return False
        for wheel in ids:
            if type(wheel) is not int or wheel not in remaining:
                return False
            remaining.remove(wheel)
    return has_gap and not remaining


def _only_clip_retention(report):
    return _only_retention(report, CLIP_REVIEW, "wheel_clip")


def refit_candidates(rows, pool):
    """A pin axle may be replaceable but cannot enter the clip-preview list."""
    for row in rows:
        if (row["scope"] not in FULL_SCOPES or row["outcome"] != "INCOMPLETE" or
                row["awaiting"] or row["failed"] or row["pending"] != ["retention"]):
            continue
        report = pool.current(row["candidate_id"])["report"]
        if _only_clip_retention(report) or _only_retention(report, PIN_REVIEW, "single_axle"):
            yield row


def review_candidates(rows, pool, reports):
    """Rank provisional previews independently. Never add them to select() or accepted."""
    review = []
    for row in rows:
        if (
            row["scope"] not in FULL_SCOPES
            or row["outcome"] != "INCOMPLETE"
            or row["awaiting"]
            or row["failed"]
            or row["pending"] != ["retention"]
        ):
            continue
        model = pool.current(row["candidate_id"])
        if not _only_clip_retention(model["report"]):
            continue
        score = reports[row["request_id"]].get("appearance", {}).get("score")
        review.append(dict(row, review_reason=CLIP_REVIEW, appearance_score=score))
    return sorted(
        review,
        key=lambda x: (
            -sum(s == "PASS" for s in x["preferences"].values()),
            sum(s == "FAIL" for s in x["preferences"].values()),
            -x["appearance_score"] if x["appearance_score"] is not None else 1,
            x["candidate_id"],
        ),
    )


def actionable(row):
    return (
        row["outcome"] == "FAILED"
        and not row["awaiting"]
        and not set(row["failed"]) & {"stability", "ground_contact", "straight_roll"}
    )
