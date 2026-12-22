"""给四轮小车的静态穿插列出两处首次续写的估计。只检查原装配，不启动生成器。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from . import probability as p
from . import probability_study as study

# 本轮采样时的数值参数。执行器版本、故障类型与生成设置另由调用方核对。
CHECK_CONFIG = "2593d07db2b54ef302ba837bfbdd818970493f0dd512bba903f42dac066a20b3"


def _caption(text):
    return " ".join(text.casefold().split())


def comparable(history, sources, caption, shape):
    """对照历史中排除同一描述与完全相同的规范装配。"""
    origin = {s["case"]: s for s in sources}
    if (len(origin) != len(sources)
            or set(origin) != {r.profile.case for r in history}
            or any(origin[r.profile.case]["group"] != r.profile.group for r in history)):
        raise ValueError("原车来源与历史记录不一致")
    groups = {s["group"] for s in sources if _caption(s["caption"]) == _caption(caption)}
    return [r for r in history if r.profile.group not in groups
            and origin[r.profile.case]["shape"] != shape]


def _describe(text, caption, family, replay=False):
    import bricknet as bn
    from verifier import verify
    from .gain import REFERENCE, reference_settings, screen_passed
    from .rollback import static_plan

    if not _caption(caption):
        raise ValueError("需要原始生成描述")
    parsed = bn.parse_sample(text)
    if parsed.error:
        raise ValueError("需要完整的 BrickNet 生成序列")
    tree = parsed.tree
    catalog = bn.load_catalog()
    names = [catalog.id_to_name[r.part_id] for r in tree.parts]

    def counts(parts):
        return (sum(name.startswith("tyre ") for name in parts),
                sum(name.startswith("wheel rim ") and "tyre" not in name for name in parts))

    if counts(names) != (4, 4):
        raise ValueError("现有记录只覆盖四个独立轮胎和四个独立轮毂")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(tree))
    options = {"config": REFERENCE} if replay else {}
    report = verify(ldr, required_wheels=4, **options)
    c = report["checks"]
    if (any(c[k]["status"] != "PASS" for k in ("parse", "wheel_count", "connectivity"))
            or c["static_collision"]["status"] != "FAIL" or c["static_collision"]["missing_meshes"]):
        raise ValueError("仅适用装配连通、四轮位和有完整碰撞证据的静态穿插")
    plan = static_plan(text, ldr, report)
    if plan is None or plan.max_keep < 2:
        raise ValueError("本次对照需要两个可行的非空前缀")
    a = plan.max_keep
    b = tree.edges[a - 1].parent or a - 1
    if not 0 < b < a or plan.locked(a) or plan.locked(b):
        raise ValueError("位置未释放已有冲突")
    shape = sha256("\n".join(sorted(ldr.splitlines())).encode()).hexdigest()
    group = sha256(_caption(caption).encode()).hexdigest()
    settings = reference_settings(report["config"]) if replay else report["config"]
    config = sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    profiles = [p.Profile(shape, group, arm, keep, len(names), *counts(names[:keep]),
                          len(c["static_collision"]["collisions"]), len(c["duplicates"]["pairs"]),
                          int(c["mechanism"]["status"] == "FAIL"), family)
                for arm, keep in (("A", a), ("B", b))]
    # 不把“直接保留前缀”与“从前缀随机续写”混作同一动作。
    before = {key: value["status"] for key, value in c.items()}
    prefix_only = {}
    for t in profiles:
        prefix_only[t.arm] = False
        if (t.tyres, t.rims) != (4, 4):
            continue
        partial = bn.parse_sample(plan.prefix(t.keep))
        if partial.error:
            continue
        new = bn.graph_to_ldr(bn.tree_to_graph(partial.tree))
        if new.splitlines() != ldr.splitlines()[:t.keep]:
            raise ValueError("仅保留前缀时装配发生变化")
        checked = verify(new, required_wheels=4, **options)
        after = {key: value["status"] for key, value in checked["checks"].items()}
        prefix_only[t.arm] = (after.get("duplicates") == "PASS"
                              and screen_passed(before, after, target="static_collision"))
    return profiles, config, prefix_only


def estimate(text, caption, *, family, use_history=True, replay=False):
    """family 由调用者显式声明。只计算初筛概率，不将推断计为本车观测。"""
    targets, config, prefix_only = _describe(text, caption, family, replay)
    history = []
    if not use_history:
        reason = "no_history"
    elif family != p.EXPERIMENT or config != CHECK_CONFIG:
        reason = "different_settings"
    else:
        archived, _ = study.old_data()
        sources = study.read(study.HERE / "probability.sources.csv")
        history = comparable(archived, sources, caption, targets[0].case)
        reason = "borrowed" if history else "no_comparable_history"
    pred = study.predict(history, targets)
    return dict(target="four_wheel_static_screen", reason=reason, replay=replay,
                cars=len({r.profile.case for r in history}),
                attempts=sum(r.attempts for r in history), hits=sum(r.hits for r in history),
                local_attempts=0, parts=targets[0].parts, collisions=targets[0].collisions,
                positions=[dict(arm=t.arm, keep=t.keep, tyres=t.tyres, rims=t.rims,
                                prefix_screen_passed=prefix_only[t.arm],
                                **pred[t.case, t.arm]) for t in targets])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="正常结束的原车 .path")
    parser.add_argument("--caption", required=True, help="生成原车的文本")
    parser.add_argument("--reference", action="store_true",
                        help="按本研究固定的模型、目标、验证器和采样设置借用历史")
    args = parser.parse_args()
    try:
        result = estimate(args.path.read_text(encoding="utf-8-sig"), args.caption,
                          family=p.EXPERIMENT, use_history=args.reference, replay=args.reference)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
