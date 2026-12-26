"""Offline, paired review of two cut points, their measured cost and verified follow-ups."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path

from decision.contract import read, require
from decision.experience import SCORES_HASH, archive, best_probe, observed
from decision.rescore import RAW_HASH
from generators import CAP
from .rollback_outcomes import inputs, parents, transition
from .vehicle_study import summarize


@lru_cache(maxsize=2)
def _originals(mode):
    return tuple(parents() if mode == "parent" else inputs())


def _verify_study(document, mode):
    m, rows = document["manifest"], document["cases"]
    originals = _originals(mode)
    require(
        not document["skipped"] and m["mode"] == mode and m["trials"] == 5
        and m["archive"] == RAW_HASH and m["scores"] == SCORES_HASH
        and m["all_draws"] == len(archive()["observations"])
        and m["all_inputs"] == len(rows) == len(originals)
        and m["ids"] == [r["id"] for r in originals],
        "回滚实验样本或版本不符",
    )
    for sample, r in zip(originals, rows, strict=True):
        require(
            all(r[k] == v for k, v in sample.items() if k not in ("ldr", "sha"))
            and r["source_sha256"] == sample["sha"]
            and r["transition"] == transition(r)
            and r["status"] in ("STOPPED", "DELIVERED")
            and (r["status"] == "DELIVERED") == (r["final"] == "ELIGIBLE")
            and 1 <= r["reports"] <= m["trials"] + 1
            and len(r["operations"]) <= m["trials"],
            "原始装配、切点、预算或复验结论不符",
        )
    require(document["summary"] == summarize(rows) | dict(total_attempts=len(rows), decode_errors={}),
            "逐车记录与合计不符")


def _check_estimate(data, trials, prediction, followups):
    first = trials[0]
    stats = observed(data, first["failed"], first["scope"], first["source"])
    train = sorted({r["source"] for r in data["observations"]
                    if r["failed"] == first["failed"] and r["scope"] == first["scope"]
                    and r["source"] != first["source"]})
    results = Counter(x["result"] for x in trials)
    n, hits, tokens = len(trials), results["PROGRESS"], sum(r["tokens"] for r in trials)
    p, cost = stats["probability"], prediction["cost"]
    value = None if p is None or cost <= 0 else 1000 * p / cost
    require(
        all(prediction[k] == v for k, v in stats.items())
        and all(x["keep"] == prediction["keep"] and x["source"] == first["source"] for x in trials)
        and prediction["training"] == train and prediction["tried"] == 0
        and prediction["held_out"] == dict(n=n, hits=hits, tokens=tokens)
        and type(cost) is int and 1 <= cost <= CAP and prediction["per_1000"] == value,
        "估计数据与留一车记录不符",
    )
    events = [followups[(r["case"], r["arm"], r["seed"])] for r in trials if r["result"] == "PROGRESS"]
    actual = [dict(tokens=r["tokens"], hit=r["result"] == "PROGRESS",
                   ok=followups.get((r["case"], r["arm"], r["seed"]), {}).get("status") == "DELIVERED")
              for r in trials]
    return dict(**stats, keep=first["keep"], arm=first["arm"], n=n, progress=hits, tokens=tokens,
                results=dict(results), cost=cost, per_1000=value, followups=events, trials=actual)


def compare(control, suffixes, gain):
    _verify_study(control, "parent")
    _verify_study(suffixes, "suffix")
    require(all(control["manifest"][k] == suffixes["manifest"][k] for k in ("code", "evaluation", "version")),
            "两批使用的实现不同")
    data = archive()
    draws = defaultdict(list)
    for trial in data["observations"]:
        draws[(trial["case"], trial["arm"])].append(trial)
    measured = {(r["case"], r["arm"], r["seed"]): r for r in suffixes["cases"]}
    predictions = {p["case"]: p for p in gain["predictions"]}
    require(len(control["cases"]) == len(predictions) == len(gain["predictions"]), "原车数量不符")
    rows = []
    for parent in control["cases"]:
        case = parent["case"]
        forecast = predictions[case]
        require(forecast["source"] == parent["source"] and len(forecast["choices"]) == 2,
                "原车和估计不匹配")
        a, b = (draws[case, arm] for arm in ("A", "B"))
        require(len(a) >= 12 and [x["seed"] for x in a] == [x["seed"] for x in b]
                and len(set(x["seed"] for x in a)) == len(a) and a[0]["keep"] > b[0]["keep"],
                "切点顺序或两组种子不同")
        by_cut = {r["keep"]: r for r in forecast["choices"]}
        choices = [_check_estimate(data, arm, by_cut[arm[0]["keep"]], measured) for arm in (a, b)]
        preferred = best_probe(forecast["choices"], "per_token")
        longest = a[0]["keep"]
        require(forecast["supported"] == (preferred is not None)
                and forecast["grouped"] == (preferred or longest) and forecast["longest"] == longest,
                "策略选择与估计不匹配")
        rows.append(dict(case=case, parent=parent, choices=choices, preferred=preferred or longest,
                         supported=preferred is not None, failed=a[0]["failed"]))
    direct = {r["case"] for r in control["cases"] if r["status"] == "DELIVERED"}
    winners = [r for r in measured.values() if r["status"] == "DELIVERED"]
    repaired = {r["case"] for r in winners}
    totals = dict(
        sampled=len(data["observations"]), tokens=sum(x["tokens"] for x in data["observations"]),
        progress=len(measured), direct=suffixes["summary"]["original_pass"],
        recovered=sum(x["transition"] == "recovered" for x in winners),
        unique_models=len({r["final_sha256"] for r in winners}),
        supported=sum(r["supported"] for r in rows),
        changed=sum(r["choices"][0]["keep"] != r["preferred"] for r in rows),
        parent=len(direct), suffix=len(repaired), either=len(direct | repaired), both=len(direct & repaired),
        parent_reports=control["summary"]["reports"], suffix_reports=suffixes["summary"]["reports"],
        suffix_reverts=suffixes["summary"]["reverts"],
    )
    require(all(totals[k] == gain[k] for k in ("supported", "changed")), "策略合计不符")
    return dict(summary=totals, rows=rows)


def page(report, out):
    out = Path(out)
    require(not out.exists() and not out.is_symlink(), "对照页已存在，请指定新文件")
    template = Path(__file__).with_name("rollback_review.html").read_text("utf8")
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8", newline="\n") as stream:
        stream.write(template.replace("__ROLLBACK_DATA__", payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="比较同车两个回滚切点与整车复验结果")
    parser.add_argument("--out", type=Path, required=True, help="离线 HTML 路径")
    for group in ("parents", "suffix", "estimates"):
        path = Path(__file__).with_name(f"rollback-{group}.example.json")
        parser.add_argument("--" + group, type=Path, default=path)
    args = parser.parse_args()
    result = compare(read(args.parents), read(args.suffix), read(args.estimates))
    page(result, args.out)
    print(result["summary"])
