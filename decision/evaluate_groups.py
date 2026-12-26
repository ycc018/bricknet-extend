"""留一辆车复评。仅比较归档里实际采样的两个切点，不外推到其他动作。"""
import argparse
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from generators import CAP
from .experience import archive, best_probe, observed
from .rollback import _prefix


def evaluate(count):
    data = archive()
    groups = defaultdict(lambda: defaultdict(list))
    for row in data["observations"]:
        groups[row["case"]][row["keep"]].append(row)
    texts = {r["case"]: r["text"] for r in map(
        json.loads, Path(__file__).with_name("mechanical.models.jsonl").read_text("utf-8").splitlines()
    )}
    predictions = []
    for case, by_keep in groups.items():
        text = texts[case]
        source = sha256(text.encode()).hexdigest()
        choices = []
        total = count(text) + 1
        for keep, trials in by_keep.items():
            first = trials[0]
            if first["source"] != source:
                raise ValueError("原车摘要不符 " + case)
            stats = observed(data, first["failed"], first["scope"], source)
            training = sorted({r["source"] for r in data["observations"]
                               if r["failed"] == first["failed"] and r["scope"] == first["scope"]
                               and r["source"] != source})
            cost = min(CAP, max(1, total - count(_prefix(text, keep))))
            p = stats["probability"]
            choices.append(dict(keep=keep, cost=cost, tried=0, training=training,
                                per_1000=1000 * p / cost if p is not None else None, **stats))
        baseline = max(by_keep)
        chosen = best_probe(choices, "per_token")
        # Inspect held-out outcomes only after both action labels are frozen.
        for choice in choices:
            trials = by_keep[choice["keep"]]
            hits = sum(t["result"] == "PROGRESS" for t in trials)
            tokens = sum(t["tokens"] for t in trials)
            choice["held_out"] = dict(hits=hits, n=len(trials), tokens=tokens)
        predictions.append(dict(case=case, source=source, longest=baseline, supported=chosen is not None,
                                grouped=chosen or baseline, choices=choices))
    result = dict(predictions=predictions, supported=sum(p["supported"] for p in predictions),
                  changed=sum(p["longest"] != p["grouped"] for p in predictions))
    for policy in ("longest", "grouped"):
        rows = [item["held_out"] for p in predictions for item in p["choices"] if p[policy] == item["keep"]]
        totals = {k: sum(row[k] for row in rows) for k in ("hits", "n", "tokens")}
        totals["per_1000"] = 1000 * totals["hits"] / totals["tokens"]
        result[policy] = totals
    return result


if __name__ == "__main__":
    from generators.bricknet import BrickNetSampler

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    model = BrickNetSampler(args.weights)
    if not model.reference_compatible():
        parser.error("需要与归档一致的 BrickNet 权重和分词器")
    result = evaluate(model.token_count)
    if args.out:
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "predictions"}, indent=2))
