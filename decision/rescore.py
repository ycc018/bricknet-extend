"""在当前验证器上重放已归档的 BrickNet 续写。无需重新加载生成模型。"""
import argparse
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

from verifier import inspect_assembly, verify
from verifier.topology import parse_model
from .contract import stage_summary
from .generation import decode, progress
from .probability_study import old_data
from .repairability import RepairStudy

HERE = Path(__file__).parent
RAW_HASH = "7c0a1dca122d4e1a10805c66efa849c7da779a3bc73aa1d21e03eeb04f27d411"


def samples():
    data = gzip.decompress((HERE / "continuations.jsonl.gz").read_bytes())
    if hashlib.sha256(data).hexdigest() != RAW_HASH:
        raise ValueError("续写文件与归档不符")
    cases = {r["case"]: r["text"] for r in map(json.loads, (HERE / "mechanical.models.jsonl")
                                               .read_text("utf-8").splitlines())}
    seen = set()
    for row, published in zip(map(json.loads, data.splitlines()), old_data()[1], strict=True):
        key = row["case"], row["arm"], row["seed"]
        if key in seen or any(str(row[k]) != str(published[k]) for k in ("case", "arm", "seed", "keep", "tokens")):
            raise ValueError(f"重复记录或索引不符 {key}")
        seen.add(key)
        yield dict(row, original=cases[row["case"]])


def score(model, row, *, fast=True):
    if row["truncated"]:
        return "NO_EOS"
    child = decode(dict(continuation=row["suffix"], tokens=row["tokens"], truncated=False),
                   model["sequence"], row["keep"])
    if "error" in child:
        return child["error"]
    if child["ldr"] == model["ldr"]:
        return "UNCHANGED"
    if fast:
        # These are necessary conditions in generation.progress. Never credit a
        # hit without running the complete local checker (including sweep).
        graph, _ = parse_model(child["ldr"])
        if graph is None:
            return "INVALID_LDR"
        assembly = inspect_assembly(graph, model["local"]["report"]["config"], 4)
        for name in ("connectivity", "duplicates", "static_collision", "wheel_count"):
            if assembly.checks[name]["status"] != "PASS":
                return name.upper()
    return "PROGRESS" if progress(model, verify(child["ldr"], required_wheels=4)) else "FAILED_RECHECK"


def replay(output):
    from .experience import scope_of

    originals = {}
    observations = []
    total = Counter()
    for i, row in enumerate(samples(), 1):
        cid = row["case"]
        if cid not in originals:
            original = RepairStudy(row["original"])
            report = verify(original.ldr, required_wheels=4)
            originals[cid] = dict(sequence=original.text, ldr=original.ldr, classification=None,
                                  local={"classification": stage_summary(report), "report": report})
        parent = originals[cid]
        status = score(parent, row)
        total[status] += 1
        keep = row["keep"]
        observations.append(dict(case=cid, arm=row["arm"], seed=row["seed"], keep=keep,
                                 source=hashlib.sha256(parent["sequence"].encode()).hexdigest(),
                                 failed=sorted(parent["local"]["classification"]["failed"]),
                                 scope=scope_of(parent, keep), tokens=row["tokens"], result=status))
        if i % 24 == 0:
            print(i, dict(total), flush=True)
    data = {"schema": 1, "source_sha256": RAW_HASH, "config": report["config"],
            "goal": "stage_one_repair", "observations": observations}
    output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
                      encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    replay(parser.parse_args().output)
