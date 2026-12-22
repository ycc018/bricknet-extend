"""Pure selection rules. Reports determine eligibility. Actions determine effort."""

from .contract import FULL_SCOPES, REQUIRED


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
            x["candidate_id"],
        ),
    )[:target]


def actionable(row):
    return (
        row["outcome"] == "FAILED"
        and not row["awaiting"]
        and not set(row["failed"]) & {"stability", "ground_contact", "straight_roll"}
    )
