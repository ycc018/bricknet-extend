"""按原车故障与第一件重写零件的作用估计冷启动收益。"""
from collections import Counter
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path

import bricknet as bn
from generators import CAP
from .rollback import _prefix

SCORES_HASH = "eafafde1f63bf5801b9cfbd0046302bc1bf16d9382456758c7a682255f2c5325"


@lru_cache(maxsize=64)
def _roles(sequence):
    parsed = bn.parse_sample(sequence)
    if parsed.error:
        return ()
    tree = parsed.tree
    catalog = bn.load_catalog()
    names = [catalog.id_to_name[part.part_id] for part in tree.parts]
    result = []
    for i, name in enumerate(names):
        if name.startswith("tyre "):
            edge = tree.edges[i - 1] if i else None
            role = "tyre" if (isinstance(edge, bn.FixedEdge) and edge.parent < i
                              and names[edge.parent].startswith("wheel rim ")) else None
        elif name.startswith("wheel rim "):
            role = "rim"
        elif "wheel pins" in name or "wheels holder" in name or "wheel holder" in name:
            role = "mount"
        elif name.startswith("car mudguard "):
            role = "guard"
        elif name.startswith("car base "):
            role = "base"
        else:
            role = "body"
        result.append(role)
    return tuple(result)


def scope_of(model, keep):
    roles = _roles(model["sequence"])
    return roles[keep] if 0 < keep < len(roles) else None


@lru_cache(maxsize=1)
def archive():
    raw = gzip.decompress(Path(__file__).with_name("stage-one.json.gz").read_bytes())
    if sha256(raw).hexdigest() != SCORES_HASH:
        raise ValueError("复验数据与归档不符")
    return json.loads(raw)


def observed(data, failed, scope, exclude_sha):
    """Match the complete set of local failures and exclude this original car."""
    goal = sorted(failed)
    comparable = [r for r in data["observations"] if r["failed"] == goal
                  and r["scope"] == scope and r["source"] != exclude_sha and scope]
    cars = len({r["source"] for r in comparable})
    n = len(comparable)
    hits = sum(row["result"] == "PROGRESS" for row in comparable)
    # Repeated draws of a single vehicle do not establish transfer to others.
    support = "NO_DATA" if not n else "LOW_SUPPORT" if cars < 2 else "OBSERVED"
    return dict(scope=scope, cars=cars, attempts=n, hits=hits, support=support,
                probability=hits / n if cars >= 2 else None)


def estimates(model, keeps, sampler, history, context):
    """An optional tie-breaker for exploratory cuts. Never authorizes an action."""
    from generators.bricknet import BrickNetSampler

    if type(sampler) is not BrickNetSampler:
        return []
    local = model["local"]
    failed = local["classification"]["failed"]
    if "static_collision" not in failed or (
        model.get("classification") and set(model["classification"]["failed"]) != set(failed)
    ):
        return []
    data = archive()
    if data["config"] != local["report"]["config"] or not sampler.reference_compatible():
        return []
    source = sha256(model["sequence"].encode()).hexdigest()
    tried = Counter(row["keep"] for row in history if row["context"] == context and row["cap"] == CAP)
    total = sampler.token_count(model["sequence"]) + 1  # Include EOS.
    rows = []
    for k in keeps:
        stats = observed(data, failed, scope_of(model, k), source)
        retained = sampler.token_count(_prefix(model["sequence"], k))
        cost = max(1, min(CAP, total - retained))
        rate = stats["probability"]
        rows.append(dict(keep=k, tried=tried[k], failed=sorted(failed), total_tokens=total,
                         retained_tokens=retained, cost=cost,
                         per_1000=1000 * rate / cost if rate is not None else None, **stats))
    return rows


def best_probe(rows, objective):
    if not rows:
        return None
    least_tried = min(row["tried"] for row in rows)
    key = "probability" if objective == "one_try" else "per_1000"
    supported = [r for r in rows if r["tried"] == least_tried and r[key] and r[key] > 0]
    return max(supported, key=lambda r: (r[key], r["keep"]))["keep"] if supported else None
