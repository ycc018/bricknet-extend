"""重放冻结四轮车样本上的局部试装次序。计数只用于静态初筛，不推断生成器成功率。"""
import argparse
import json
from pathlib import Path

import bricknet as bn
from verifier import verify

from .mechanical_study import load_models
from .repair_review import review
from .repair_rules import diagnose
from .repairability import RepairStudy


def replay(searches, budget):
    """每次搜索到首个可行装配就停止。只有观测过的搜索前缀可用于回放。"""
    if type(budget) is not int or budget <= 0:
        raise ValueError("预算应为正整数")
    used = 0
    for s in searches:
        n = s["trials"]
        if type(n) is not int or n < 0 or s["status"] not in ("found", "over_limit", "unknown", "blocked"):
            raise ValueError("搜索记录不完整")
        if s["status"] == "unknown" and (s.get("reason") != "budget" or used + n < budget):
            raise ValueError("缺少继续回放的证据")
        if used + n > budget:
            return False, budget
        used += n
        if s["status"] == "found":
            return True, used
        if used == budget:
            break
    return False, used


def _paired(rows, expanded):
    trials = {r["case"]: r["search"] for r in expanded}
    cases = {r["case"] for r in rows if r["next"] != "DIAGNOSIS_ONLY"}
    if (not cases or set(trials) != cases or len(trials) != len(expanded)
            or len({r["case"] for r in rows}) != len(rows)):
        raise ValueError("样本重复或两个方案的评估集合不一致")
    return [(r, trials[r["case"]]) for r in rows if r["case"] in cases]


def compare(rows, expanded, budgets):
    """三种次序使用相同的每车预算。不同搜索之间的重复试装也计入成本。"""
    paired = _paired(rows, expanded)
    results = []
    for cap in budgets:
        totals = {k: dict(budget=cap, policy=k, cars=len(paired), hits=0, trials=0)
                  for k in ("targeted", "expanded", "targeted_then_expanded")}
        for r, trial in paired:
            small = [p["search"] for p in r["probes"]]
            wide = [trial]
            for row, order in zip(totals.values(), (small, wide, small + wide), strict=True):
                found, used = replay(order, cap)
                row["hits"] += int(found)
                row["trials"] += used
        results.extend(totals.values())
    return results


def preference_bound(rows, expanded, budgets):
    """事后枚举将一条非删除建议提到最前的结果。扩大搜索仍在最后，不增加新方案。"""
    paired = _paired(rows, expanded)
    results = []
    for cap in budgets:
        rec = dict(budget=cap, cars=len(paired), choices=0, fixed=0, best=0,
                   extra=[], saved_on_common=0)
        for r, trial in paired:
            probes = r["probes"]
            default = [p["search"] for p in probes] + [trial]
            orders = [default]
            for i, p in enumerate(probes):
                if i and p["edit"] != "delete":
                    orders.append([default[i]] + default[:i] + default[i+1:])
            rec["choices"] += int(len(orders) > 1)
            hit, cost = replay(default, cap)
            wins = [n for ok, n in (replay(order, cap) for order in orders) if ok]
            rec["fixed"] += int(hit)
            rec["best"] += int(bool(wins))
            if hit:
                rec["saved_on_common"] += cost - min(wins)
            elif wins:
                rec["extra"].append(r["case"])
        results.append(rec)
    return results


def collect():
    rows, expanded = [], []
    for m in load_models():
        r = review(m["text"], budget=100)
        rows.append(dict(case=m["case"], group=m["group"], **r))
        if r["next"] == "DIAGNOSIS_ONLY":
            continue
        study = RepairStudy(m["text"])
        search = study.solve(1, budget=100, max_edits=2)
        row = dict(case=m["case"], search=search.summary())
        if search.witness:
            tree = bn.parse_sample(search.witness.text).tree
            row["after"] = diagnose(verify(bn.graph_to_ldr(bn.tree_to_graph(tree)), required_wheels=4))
            if row["after"]["status"] == "FAIL":
                raise ValueError("扩大搜索后的试装未通过复验")
        expanded.append(row)
    return rows, expanded


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新目录，保存两组逐车记录与汇总")
    a = parser.parse_args(argv)
    a.output.mkdir(parents=True, exist_ok=False)
    rows, expanded = collect()
    budgets = (5, 10, 20, 25, 40, 50, 100)
    results = compare(rows, expanded, budgets)
    bound = preference_bound(rows, expanded, budgets)
    for name, data in (("52-cases", rows), ("expanded", expanded), ("summary", results),
                       ("preference-bound", bound)):
        (a.output / (name + ".jsonl")).write_text(
            "".join(json.dumps(x, ensure_ascii=False, allow_nan=False) + "\n" for x in data),
            encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
