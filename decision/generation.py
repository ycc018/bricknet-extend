"""Bind rollback choices to one verified version, generator and goal."""

import json
import os
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

import bricknet as bn

from .contract import require, stage_summary
from .gain import Batch, choose_rollback
from .mechanical_features import wheel_sets
from .mechanical_probes import _decode, common_prefix
from .repairability_sampling import CAP, PARAMS, _draw, _network
from .rollback import _prefix, scope_options, static_plan


def _signature(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


class BrickNetSampler:
    """Load local weights once and only if an action is dispatched."""

    def __init__(self, weights=None):
        base = Path(os.environ.get("BRICKNET_DATA", ".bricknet-data"))
        self.root = (
            Path(weights) if weights else base / "models" if (base / "models/Qwen3-0.6B").is_dir() else base
        )
        self.network = None
        self.dirs = tuple(self.root / x for x in ("Qwen3-0.6B", "BrickNet-0.6B-PT", "BrickNet-0.6B-SFT"))
        manifest = [
            (p.parent.name, p.name, p.stat().st_size, p.stat().st_mtime_ns)
            for folder in self.dirs
            for p in sorted(folder.glob("*"))
            if p.is_file()
        ]
        self.identity = "bricknet-pt-sft-" + _signature(manifest)

    def __call__(self, caption, prefix, seed):
        if self.network is None:
            for d in self.dirs:
                if not d.is_dir():
                    raise FileNotFoundError(f"缺少本地模型目录 {d}")
            import torch

            if not torch.cuda.is_available():
                raise RuntimeError("本机未提供 CUDA，无法调用 BrickNet 续写")
            self.network = _network(self.root)
        item = {"base": caption.strip() + "\n" + prefix, "forced": ""}
        return _draw(*self.network, [item], seed)[0]


def _keeps(model):
    text, ldr = model["sequence"], model["ldr"]
    native = model["local"]["report"]
    static = static_plan(text, ldr, native)
    scopes = scope_options(text, ldr, native)
    external = model.get("report") is not None
    if external:
        # A local collision can bound the prefix, but it is not evidence of
        # the lock (or any other failure) reported by the external verifier.
        scopes = [
            s
            for s in scopes
            if any(
                s.reason in {src["code"] for src in f["sources"]} and set(s.parts).intersection(f["parts"])
                for f in model["findings"]
            )
        ]
    keeps = set(static.candidates if static and not external else ())
    keeps.update(x.keep for x in scopes if x.can_rollback)
    cap = static.max_keep if static else len(native["parts"]) - 1
    # Angle-zero interference may only be seen by motion checks. A preserved
    # prefix containing both endpoints cannot release such a hard constraint.
    for joint in native["joints"]:
        rotation = joint["rotation"]
        if joint["target"] and rotation.get("reason") == "INITIAL_INTERFERENCE":
            a, b = sorted(rotation["parts"])
            cap = min(cap, b)
            if not external:
                keeps.update((a, b))
    for f in model.get("findings", ()):
        ids = f["parts"]
        kind = f["category"]
        if kind in ("A3", "A4") and len(ids) == 2:
            cap = min(cap, max(ids))
            keeps.update(ids)
        elif kind in ("A2", "B1", "B2", "B3", "B4", "C1", "C2", "C3", "C4") and ids:
            # At least one implicated part must be open to regeneration.
            cap = min(cap, max(ids))
            keeps.update((min(ids), max(ids)))
    return sorted((k for k in keeps if k > 0), reverse=True), cap, [s.as_dict() for s in scopes]


def plan(model, prompt, identity, history, remaining_tokens, *, objective="per_token"):
    if not model["sequence"] or not model["local"]:
        return {"keep": None, "reason": "no_aligned_sequence"}
    if model["local"]["report"]["checks"]["parse"]["status"] != "PASS":
        return {"keep": None, "reason": "parse"}
    scope = model["classification"] or model["local"]["classification"]
    if scope["outcome"] != "FAILED":
        return {"keep": None, "reason": "not_failed"}
    if model["classification"] and any(
        k in scope["failed"] for k in ("stability", "ground_contact", "straight_roll")
    ):
        return {"keep": None, "reason": "needs_whole_vehicle_evidence"}
    keeps, limit, scopes = _keeps(model)
    # Task-specific transport IDs are deliberately unique. The actual
    # measurement and any new conditions, not those IDs, define comparability.
    evidence = None
    if model["report"] is not None:
        evidence = {k: v for k, v in model["report"].items() if k not in {"request_id", "candidate_id"}}
        evidence["recheck_context"] = model.get("evidence")
    context = _signature(
        {
            "schema": 1,
            "goal": "stage_one_repair",
            "prompt": prompt,
            "model": identity,
            "cap": CAP,
            "params": PARAMS,
            "sha256": model["sha256"],
            "sequence": model["sequence"],
            "version": model["version"],
            "failed": scope["failed"],
            "evidence": evidence,
            "config": model["local"]["report"]["config"],
        }
    )
    choice = choose_rollback(
        keeps,
        (Batch(**row) for row in history),
        context=context,
        max_keep=limit,
        cap=CAP,
        remaining_tokens=remaining_tokens,
        objective=objective,
    )
    keep = choice.selected or choice.probe
    ranked = [dict(asdict(e), rate=e.rate, per_1000=e.per_1000) for e in choice.ranking]
    return {
        "context": context,
        "keep": keep,
        "max_keep": limit,
        "keeps": keeps,
        "scopes": scopes,
        "reason": choice.reason,
        "ranking": ranked,
        "objective": objective,
        "need_data": list(choice.need_data),
        "excluded": list(choice.excluded),
        "prefix": _prefix(model["sequence"], keep) if keep else "",
    }


def decode(raw, original=None, keep=0):
    """Validate EOS independently of BrickNet's ability to parse a truncated prefix."""
    require(type(raw.get("tokens")) is int and 1 <= raw["tokens"] <= CAP, "生成长度越界")
    require(type(raw.get("truncated")) is bool and isinstance(raw.get("continuation"), str), "生成记录无效")
    if raw["truncated"]:
        return {"error": "NO_EOS"}
    require((original is None and keep == 0) or (original and keep > 0), "无效回滚前缀")
    prefix = _prefix(original, keep) if keep else ""
    text = prefix + raw["continuation"]
    parsed = bn.parse_sample(text)
    if parsed.error or not parsed.tree.parts:
        return {"error": "INVALID_SEQUENCE", "detail": str(parsed.error)}
    if keep:
        before = bn.parse_sample(original).tree
        if common_prefix(before, parsed.tree) < keep:
            return {"error": "PREFIX_CHANGED"}
    sequence, ldr = _decode(parsed.tree)
    return {"text": sequence, "ldr": ldr}


def progress(model, after):
    """Local progress per draw. Never treats a partial recheck as whole-car success."""
    if not after or after["status"] == "FAIL":
        return False
    old = model["local"]["classification"]["states"]
    current = stage_summary(after)["states"]
    goals = (model["classification"] or model["local"]["classification"])["failed"]
    if not goals or any(current.get(k) != "PASS" for k in goals):
        return False
    if any(v == "PASS" and current.get(k) != "PASS" for k, v in old.items()):
        return False
    if any(
        current.get(k) != "PASS"
        for k in ("parse", "connectivity", "duplicate", "static_collision", "wheel_count")
    ):
        return False
    catalog = bn.load_catalog()
    names = [catalog.id_to_name[catalog.stem_to_id[s]] for s in after["parts"]]
    wheels, unresolved = wheel_sets(names, after["connections"])
    return len(wheels) == 4 and not unresolved
