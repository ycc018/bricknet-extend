"""预测评估。按描述留一，按车等权，严格区分第一次预测与本车观察后的更新。"""
from collections import defaultdict
import csv
from dataclasses import dataclass
from math import log, log1p
from pathlib import Path
from statistics import mean

from .probability import METHODS, History, Profile, forecast

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Scores:
    brier: float
    log_loss: float
    predicted: float
    observed: float


def errors(rows):
    """每行是一个位置的预测、成功次数、尝试次数。先对位置内平均，再等权平均。"""
    data = list(rows)
    if not data or any(not 0 < q < 1 or not 0 <= h <= n or n < 1 for q, h, n in data):
        raise ValueError("概率或实测记录无效")
    return Scores(mean((h * (1-q)**2 + (n-h) * q**2) / n for q, h, n in data),
                  mean((-h * log(q) - (n-h) * log1p(-q)) / n for q, h, n in data),
                  mean(q for q, h, n in data), mean(h/n for q, h, n in data))


def read(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def profiles(rows):
    keys = ("keep", "parts", "tyres", "rims", "collisions", "duplicates", "mechanism_fail")
    return [Profile(r["case"], r["group"], r["arm"], **{k: int(r[k]) for k in keys}) for r in rows]


def _by_seed(outcomes):
    result = defaultdict(dict)
    for r in outcomes:
        group = result[r["case"], r["arm"]]
        seed, hit = int(r["seed"]), int(r["hit"])
        if seed in group or seed < 0 or hit not in (0, 1):
            raise ValueError("同一原车、位置、随机种子只允许一条二值记录")
        group[seed] = hit
    return result


def summarize(x, y):
    index = {(v.case, v.arm): v for v in x}
    data = _by_seed(y)
    if not x or len(index) != len(x) or set(index) != set(data):
        raise ValueError("原车、位置与观测不对应")
    if any(index[r["case"], r["arm"]].keep != int(r["keep"]) for r in y):
        raise ValueError("实测位置与预先登记的位置不符")
    for name, arm in index:
        if ((name, "A") not in index or (name, "B") not in index
                or data[name, "A"].keys() != data[name, "B"].keys()
                or index[name, "A"].keep <= index[name, "B"].keep
                or index[name, "A"].group != index[name, "B"].group):
            raise ValueError("一车两处需要相同的种子集合和一致的描述")
    return [History(index[key], len(data[key]), sum(data[key].values())) for key in index]


def old_data():
    x = profiles(read(HERE / "probability.history.csv"))
    y = read(HERE / "order.example.csv")
    y.extend(r for r in read(HERE / "transfer.example.csv") if r["arm"])
    return summarize(x, y), y


def predict(training, targets, methods=METHODS):
    return {(x.case, x.arm): {m: forecast(training, x, m) for m in methods} for x in targets}


def leave_groups(histories, methods=METHODS):
    result = {}
    for group in sorted({r.profile.group for r in histories}):
        training = [r for r in histories if r.profile.group != group]
        holdout = [r.profile for r in histories if r.profile.group == group]
        if not training:
            raise ValueError("至少需要两个不同描述组")
        result.update(predict(training, holdout, methods))
    return result


def score(rows, pred, method):
    return errors((pred[v.profile.case, v.profile.arm][method], v.hits, v.attempts) for v in rows)


def choose_score(rows, pred, method):
    """按第一次机会选一个位置。返回选择后的初筛率以及平均选 A 的概率。"""
    obs = {(r.profile.case, r.profile.arm): r.hits/r.attempts for r in rows}
    selected, first_a = [], []
    for name in sorted({c for c, arm in obs}):
        if method in ("A", "B", "random"):
            weight = {"A": 1, "B": 0, "random": .5}[method]
        else:
            weight = int(pred[name, "A"][method] >= pred[name, "B"][method])
        selected.append(weight * obs[name, "A"] + (1-weight) * obs[name, "B"])
        first_a.append(weight)
    return mean(selected), mean(first_a)


def failure_rows(outcomes, predictions, method, failures, strength):
    """按预先递增的种子顺序，观察了 k 次失败后，用第 k+1 批打分。"""
    groups = _by_seed(outcomes)
    if type(failures) is not int or failures < 0 or any(len(v) <= failures for v in groups.values()):
        raise ValueError("下一次观测不足")
    out = []
    for key, trials in groups.items():
        seq = [trials[s] for s in sorted(trials)]
        if not any(seq[:failures]):
            q = predictions[key][method]
            if strength is not None:
                q = q * strength / (strength + failures)
            out.append((q, seq[failures], 1))
    return out


def show(rows, pred):
    for method in METHODS:
        sc = score(rows, pred, method)
        chance, count = choose_score(rows, pred, method)
        print(f"{method:<11}  Brier={sc.brier:.6f}  log={sc.log_loss:.5f}  "
              f"pred={sc.predicted:.2%}  observed={sc.observed:.2%}  "
              f"selected={chance:.2%}  choose_A={count:.2%}")
    for key in ("A", "B", "random"):
        print(f"{key:<11}  selected={choose_score(rows, pred, key)[0]:.2%}")


def main():
    old, _ = old_data()
    print("Development, leave one caption out")
    show(old, leave_groups(old))
    targets = profiles(read(HERE / "probability.new.csv"))
    predictions = predict(old, targets)
    results = read(HERE / "probability.observations.csv")
    print("Held out, new captions")
    show(summarize(targets, results), predictions)


if __name__ == "__main__":
    main()
