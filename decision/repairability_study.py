"""复核四轮车两处静态编辑，先求解，再和旧的真实随机续写记录匹配。"""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from pathlib import Path
from statistics import mean

from . import mechanical_study as ms
from .repairability import RepairStudy, export


def cohort():
    return [c for c in ms.load_models() if c["case"] not in ms.EXAMPLES and not c["case"].startswith("w-")]


def monotone(late, early):
    """允许编辑更多原始位置后，可沿用原解。unknown 不参与反证。"""
    return (late["status"] != "found" or early["status"] == "unknown"
            or (early["status"] == "found" and early["minimum"] <= late["minimum"]))


def join(records):
    lookup = {(row["case"], row["arm"]): row for row in records}
    history = ms.main_cohort(ms.dataset()[0])
    if (len(lookup) != len(records)
            or set(lookup) != {(x.profile.case, x.profile.arm) for x in history}):
        raise ValueError("位置重复或不齐全")
    out = []
    for entry in history:
        p = entry.profile
        row = lookup[p.case, p.arm]
        if p.keep != row["keep"]:
            raise ValueError("回退位置不一致")
        out.append(dict(row, group=p.group, attempts=entry.attempts, hits=entry.hits))
    return out


def tabulate(results):
    groups = defaultdict(list)
    for row in results:
        key = str(row["minimum"]) if row["status"] == "found" else row["status"]
        groups[key].append(row)
    rows = []
    for name, subset in sorted(groups.items()):
        rows.append(dict(status=name, cuts=len(subset), cars=len({x["case"] for x in subset}),
                         trials=sum(x["trials"] for x in subset),
                         random_positive_cuts=sum(x["hits"] > 0 for x in subset),
                         hits=sum(x["hits"] for x in subset), attempts=sum(x["attempts"] for x in subset),
                         mean_per_cut=mean(x["hits"]/x["attempts"] for x in subset)))
    return rows


def indicators(r):
    """对照仅适用于本次完整的两处搜索。不编码真实续写结果或试验耗时。"""
    status, d = r["status"], r["minimum"]
    if ((status == "found" and d not in (1, 2)) or
            (status != "found" and (d is not None or status not in ("blocked", "over_limit")))):
        raise ValueError("需要查完且在本批次分组内的位置")
    return [int(d == 1), int(d == 2), int(status == "blocked")]


def predict(history, features, records):
    """保持原模型特征、惩罚和分组方法不变，只追加动作空间相关的指示变量。"""
    import numpy as np
    from scipy.special import expit

    data = sorted(history, key=lambda h: (h.profile.case, h.profile.keep))
    lookup = {(r["case"], r["arm"]): r for r in records}
    keys = [(h.profile.case, h.profile.arm) for h in data]
    groups = np.array([h.profile.group for h in data])
    if (len(set(groups)) < 2 or len(lookup) != len(records) or len(keys) != len(lookup)
            or set(keys) != set(lookup)
            or any(lookup[k]["keep"] != h.profile.keep for k, h in zip(keys, data))):
        raise ValueError("位置清单与预测输入不一致或描述组不足")
    n = np.array([h.attempts for h in data])
    hits = np.array([h.hits for h in data])
    result = {key: {} for key in keys}
    for method in ("base", "with_edits"):
        x = np.array([ms._design(h.profile, features[key], ()) +
                      (indicators(lookup[key]) if method == "with_edits" else [])
                      for h, key in zip(data, keys)])
        for group in sorted(set(groups)):
            train = groups != group
            beta = ms._fit(x[train], n[train], hits[train])
            for i in np.flatnonzero(~train):
                result[keys[i]][method] = float(expit(x[i] @ beta))
    return result


def compare(path, output=None):
    rows = ms.ps.read(path)
    records = [dict(case=r["case"], arm=r["arm"], keep=int(r["keep"]), status=r["status"],
                    minimum=int(r["minimum"]) if r["minimum"] else None) for r in rows]
    trusted = join(records)
    if any((a["group"], a["hits"], a["attempts"]) != (b["group"], int(b["hits"]), int(b["attempts"]))
           for a, b in zip(sorted(trusted, key=lambda r: (r["case"], r["arm"])),
                           sorted(rows, key=lambda r: (r["case"], r["arm"])), strict=True)):
        raise ValueError("实验结果和冻结续写记录不符")
    raw, features = ms.dataset()
    data = ms.main_cohort(raw)
    pred = predict(data, features, records)
    for method in ("base", "with_edits"):
        score = ms.ps.score(data, pred, method)
        choice, first_a = ms.ps.choose_score(data, pred, method)
        print(f"{method} Brier={score.brier:.6f} logloss={score.log_loss:.6f} "
              f"selected={choice:.6f} A={first_a:.3f}")
    selected = {c: [pred[c, "A"][m] >= pred[c, "B"][m] for m in ("base", "with_edits")]
                for c, _ in pred}
    print("changed", sum(x != y for x, y in selected.values()))
    by_desc = defaultdict(list)
    for h in data:
        by_desc[h.profile.group].append(h)
    print("descriptions_with_lower_brier", sum(
        ms.ps.score(g, pred, "with_edits").brier < ms.ps.score(g, pred, "base").brier
        for g in by_desc.values()), "/", len(by_desc))
    if output:
        write_rows(output, [dict(**r, **pred[r["case"], r["arm"]]) for r in rows])


def solve_pair(job):
    car, folder, budget = job
    study = RepairStudy(car["text"])
    rows = []
    for arm in ("A", "B"):
        result = study.solve(car[arm], max_edits=2, budget=budget)
        label = car["case"]+"-"+arm
        export(folder, label, result)
        rows.append(dict(case=car["case"], arm=arm, keep=car[arm], status=result.status,
                         lower_bound=result.lower_bound, minimum=result.minimum, trials=result.trials,
                         reason=result.reason, touched=len(result.witness.touched) if result.witness else None,
                         mechanism=result.witness.mechanism if result.witness else None))
    if not monotone(*rows):
        raise ValueError("放开前缀后原解没有保留 " + car["case"])
    return rows


def write_rows(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def run(output, workers=1, budget=5000):
    folder = output / "evidence"
    folder.mkdir(exist_ok=True, parents=True)
    rows = []
    jobs = [(c, folder, budget) for c in cohort()]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for pair in pool.map(solve_pair, jobs):
            rows.extend(pair)
            print(pair[0]["case"], [(x["minimum"], x["status"], x["trials"]) for x in pair], flush=True)
    joined = join(rows)
    summary = tabulate(joined)
    write_rows(output / "positions.csv", joined)
    write_rows(output / "summary.csv", summary)
    for row in summary:
        print(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--compare", type=Path, help="从已保存的 positions.csv 做按描述留一对照")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--budget", type=int, default=5000)
    args = parser.parse_args()
    if args.compare:
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
        compare(args.compare, args.output / "predictions.csv" if args.output else None)
    elif args.output:
        run(args.output, workers=args.workers, budget=args.budget)
    else:
        parser.error("请指定结果目录或 --compare 输入")
