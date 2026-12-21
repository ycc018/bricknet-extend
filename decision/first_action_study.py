"""按独立批次重算预警、首次碰撞和静态初筛，保留未触发预警的实验。"""
from collections import defaultdict
from dataclasses import dataclass

from .probability_study import HERE, read


@dataclass(frozen=True)
class Results:
    positions: int
    attempts: int
    collisions: int
    hits: int
    tokens: int


def statistics(rows, repeats):
    """要求同一前缀的事前风险和一次选点在所有重复观测间保持一致。"""
    locations = {}
    seen = set()
    for r in rows:
        case, arm, seed = r["case"], r["arm"], int(r["seed"])
        loc = (case, arm)
        q, keep, selected = float(r["q"]), int(r["keep"]), int(r["selected"])
        blocked, hit = int(r["collision"]), int(r["hit"])
        if (not case or arm not in ("A", "B") or seed < 0 or not 0 <= q <= 1 or keep <= 0
                or int(r["flag"]) != int(q >= .95) or not 0 < int(r["tokens"]) <= 640
                or selected not in (0, 1) or hit not in (0, 1)
                or blocked != int(r["first"] == "collision") or (hit and (blocked or r["error"]))
                or (case, arm, seed) in seen):
            raise ValueError("样本重复或数据不一致")
        seen.add((case, arm, seed))
        if locations.setdefault(loc, (keep, q, selected)) != (keep, q, selected):
            raise ValueError("同一位置的选择随实测结果变化")
    seeds = {i for _, _, i in seen}
    if not rows or len(seeds) != repeats or len(seen) != repeats * len(locations):
        raise ValueError("批次不完整")
    for case in {name for name, _ in locations}:
        if any((case, a) not in locations for a in "AB"):
            raise ValueError("仅有一处位置")
        ka, qa, sa = locations[case, "A"]
        kb, qb, sb = locations[case, "B"]
        if ka <= kb or sa + sb != 1 or sb != int(qa >= .95 > qb):
            raise ValueError("不符合事前位置或选择规则")

    def total(group):
        return Results(len(group) // repeats, len(group), sum(int(r["collision"]) for r in group),
                       sum(int(r["hit"]) for r in group), sum(int(r["tokens"]) for r in group))

    return dict(all=total(rows), warned=total([r for r in rows if int(r["flag"])]),
                unflagged=total([r for r in rows if not int(r["flag"])]),
                A=total([r for r in rows if r["arm"] == "A"]),
                B=total([r for r in rows if r["arm"] == "B"]),
                selected=total([r for r in rows if int(r["selected"])]))


def archive():
    group = defaultdict(list)
    for r in read(HERE / "first_action.observations.csv"):
        group[r["study"]].append(r)
    sizes = {"discovery": 12, "extra": 6, "wheel": 6}
    if group.keys() != sizes.keys():
        raise ValueError("对照组不全")
    return {k: statistics(group[k], n) for k, n in sizes.items()}


if __name__ == "__main__":
    for label, stats in archive().items():
        print(label)
        for name, r in stats.items():
            print(f"  {name:10s}  positions={r.positions:2d}  n={r.attempts:3d}  "
                  f"collisions={r.collisions:3d}  hits={r.hits:2d}  tokens={r.tokens:6d}")
