"""回顾性对照。按描述留一，训练时二项似然，报告时每车的两个切点等权。"""
import argparse
from collections import Counter
import csv
import json
from math import log1p
from pathlib import Path
from statistics import mean

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from . import probability_study as ps

EXAMPLES = ("n09-12203-0", "n10-12101-0")
FEATURES = ("direct", "negative_gap", "split", "supports_kept")
METHODS = {"base": (), **{name: (i,) for i, name in enumerate(FEATURES)}, "all": tuple(range(4))}


def load_models():
    raw = (ps.HERE / "mechanical.models.jsonl").read_text(encoding="utf-8")
    cases = [json.loads(line) for line in raw.splitlines()]
    if len({c["case"] for c in cases}) != len(cases):
        raise ValueError("原车样本重复")
    return cases


def extract(car):
    """仅用冻结装配和两个回退位置重新产生原车特征。字段与 CSV 逐项对齐。"""
    from .mechanical_features import analyze

    d = analyze(car["text"], [car["A"], car["B"]])
    if (len(d["wheels"]) != 4 or d["missing_meshes"] or d["unresolved"]
            or any(x["locked_pairs"] for x in d["cuts"]) or car["A"] <= car["B"]):
        raise ValueError("样本必须为有四对独立轮胎和轮毂的完整原车，且位置合法")
    rows = []
    for arm, cut in zip("AB", d["cuts"], strict=True):
        k = cut["keep"]
        gap = d["min_gap_ldu"]
        row = dict(case=car["case"], group=car["group"], arm=arm, keep=k, parts=len(d["parts"]),
                   tyres=sum(w["tyre"] < k for w in d["wheels"]),
                   rims=sum(w["rim"] < k for w in d["wheels"]),
                   collisions=sum(h["depth_ldu"] is not None for h in d["faults"]),
                   duplicates=sum(h["duplicate"] for h in d["faults"]),
                   mechanism_fail=int(d["mechanism"] == "FAIL"), complete=cut["complete"],
                   split=cut["split"], cross_hits=cut["cross_hits"], direct_hits=d["direct_hits"],
                   support_hits=d["support_hits"], both_supports_kept=cut["both_supports_kept"],
                   rotation_pass=d["rotation_pass"], rotation_fail=d["rotation_fail"],
                   gap_ldu=None if gap is None else round(gap, 6))
        rows.append({key: str(value) if value is not None else "" for key, value in row.items()})
    return d, rows


def reachable_moves(d, keep):
    return [s["root"] for s in d["rigid_moves"] if s["root"] >= keep and s["covers_all"]]


def _search(tree, step, before):
    """穷举同类凸点安装位姿。先做整车几何检查，找到一个通过完整初筛的实例就留证。"""
    import bricknet as bn
    from . import mechanical_probes as probes

    if not isinstance(tree.edges[step-1], bn.StudEdge):
        raise ValueError("此对照仅包含凸点安装")
    choices = probes.stud_options(tree, step)
    ok = False
    for choice in choices:
        candidate = probes.stud_move(tree, step, choice)
        quick = probes.static(candidate)
        if quick["other_static_ok"] and not quick["pairs"] and not ok:
            if probes.common_prefix(tree, candidate) < step:
                raise ValueError("原前缀改变")
            d = probes.analyze(bn.serialize_tree(candidate), [])
            ok = probes.screen(before, d)
    return len(choices), ok


def verify_inputs(data, features, *, single_move=False):
    import bricknet as bn

    cars = load_models()
    expected = {(c["case"], a) for c in cars for a in "AB"}
    if expected != set(features):
        raise ValueError("车型清单不一致")
    positions = {(h.profile.case, h.profile.arm): h for h in data}
    poses = 0
    counts = Counter()
    for car in cars:
        case = car["case"]
        d, rows = extract(car)
        if any(r != features[case, r["arm"]] for r in rows):
            raise ValueError("冻结特征与原车复验不符 " + case)
        if not single_move or (case, "A") not in positions:
            continue
        tree = bn.parse_sample(car["text"]).tree
        found = {}
        for j in reachable_moves(d, car["B"]):
            n, found[j] = _search(tree, j, d["checks"])
            poses += n
        for arm in "AB":
            roots = reachable_moves(d, car[arm])
            counts[bool(roots), any(found[j] for j in roots), positions[case, arm].hits > 0] += 1
    print("reproduced", len(features), "feature rows")
    if single_move:
        print("poses", poses, "by (covers all, one-move witness, random hit)", dict(counts))


def dataset():
    rows = ps.read(ps.HERE / "mechanical.features.csv")
    features = {(v["case"], v["arm"]): v for v in rows}
    before, y = ps.old_data()
    y += ps.read(ps.HERE / "first_action.observations.csv")
    histories = ps.summarize(ps.profiles(rows), y)
    lookup = {(h.profile.case, h.profile.arm): h.profile for h in histories}
    for p in [r.profile for r in before] + ps.profiles(ps.read(ps.HERE / "probability.new.csv")):
        if lookup[p.case, p.arm] != p:
            raise ValueError("机械特征与原基线的位置或参数不一致")
    return histories, features


def main_cohort(histories):
    return [h for h in histories if h.profile.case not in EXAMPLES and not h.profile.case.startswith("w-")]


def flags(row):
    def binary(key, predicate):
        return int(predicate(float(row[key]))) if row[key] != "" else None
    return (binary("direct_hits", lambda x: x > 0), binary("gap_ldu", lambda x: x < 0),
            binary("split", lambda x: x > 0), binary("both_supports_kept", lambda x: x > 0))


def _design(p, row, extra):
    x = [1, int(p.arm == "A"), p.keep / p.parts, (p.parts - p.keep) / 40,
         (p.tyres + p.rims) / 8, log1p(p.collisions) / 4, int(p.duplicates > 0), p.mechanism_fail]
    z = flags(row)
    for i in extra:
        x.extend([int(z[i] == 1), int(z[i] is None)])
    return x


def _fit(x, n, hits):
    # 复现 probability._structure 的固定惩罚与截距。只将当前训练折传入。
    if hits.sum() in (0, n.sum()):
        prior = (hits.sum() + .5) / (n.sum() + 1)
        return np.array([np.log(prior / (1 - prior))] + [0.] * (x.shape[1] - 1))

    def objective(beta):
        z = x @ beta
        loss = np.sum(n * np.logaddexp(0, z) - hits * z) + beta[1:] @ beta[1:]
        grad = x.T @ (n * expit(z) - hits)
        grad[1:] += 2 * beta[1:]
        return loss, grad

    opt = minimize(objective, np.zeros(x.shape[1]), method="L-BFGS-B", jac=True,
                   options={"ftol": 1e-13, "gtol": 1e-8})
    if not opt.success or not np.isfinite(opt.fun):
        raise ValueError("未得到可靠的拟合结果")
    return opt.x


def cross_validate(histories, features):
    data = sorted(histories, key=lambda h: (h.profile.case, h.profile.keep))
    groups = np.array([h.profile.group for h in data])
    keys = [(h.profile.case, h.profile.arm) for h in data]
    if len(set(groups)) < 2 or len(set(keys)) != len(keys):
        raise ValueError("需要多组描述和不重复的位置")
    n = np.array([h.attempts for h in data])
    hits = np.array([h.hits for h in data])
    pred = {key: {} for key in keys}
    for method, extra in METHODS.items():
        x = np.array([_design(h.profile, features[key], extra) for h, key in zip(data, keys)])
        for group in sorted(set(groups)):
            train = groups != group
            beta = _fit(x[train], n[train], hits[train])
            for i in np.flatnonzero(~train):
                pred[keys[i]][method] = float(expit(x[i] @ beta))
    return pred


def describe(data, features):
    for i, name in enumerate(FEATURES):
        for flag in (0, 1, None):
            subset = [h for h in data if flags(features[h.profile.case, h.profile.arm])[i] == flag]
            if not subset:
                continue
            print(f"{name}={flag} cars={len({h.profile.case for h in subset})} "
                  f"cuts={len(subset)} trials={sum(h.hits for h in subset)}/{sum(h.attempts for h in subset)} "
                  f"mean={mean(h.hits/h.attempts for h in subset):.4f}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="逐位置的留出预测 CSV")
    parser.add_argument("--verify-inputs", action="store_true", help="从 52 辆原车重新提取特征")
    parser.add_argument("--single-move", action="store_true", help="同时检查只改一处安装关系的修复范围")
    args = parser.parse_args(argv)
    all_rows, features = dataset()
    data = main_cohort(all_rows)
    if args.verify_inputs or args.single_move:
        verify_inputs(data, features, single_move=args.single_move)
    pred = cross_validate(data, features)
    print(len(data)//2, "cars", len(set(h.profile.group for h in data)), "descriptions",
          len(data), "cuts", sum(h.attempts for h in data), "trials")
    print("hits per cut", dict(Counter(h.hits for h in data)))
    describe(data, features)
    for method in METHODS:
        s = ps.score(data, pred, method)
        choice, first_a = ps.choose_score(data, pred, method)
        print(f"{method:14} Brier={s.brier:.6f} logloss={s.log_loss:.6f} "
              f"select={choice:.4f} fraction_A={first_a:.3f}")
    for method in ("A", "B", "random"):
        print(method, "select", round(ps.choose_score(data, pred, method)[0], 4))
    if args.output:
        with args.output.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["case", "group", "arm", "keep", "hits", "attempts", *METHODS])
            for h in data:
                p = h.profile
                writer.writerow([p.case, p.group, p.arm, p.keep, h.hits, h.attempts,
                                 *(pred[p.case, p.arm][m] for m in METHODS)])


if __name__ == "__main__":
    main()
