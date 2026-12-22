"""无历史时检查第一件新增零件的碰撞风险。仅预警，不将未覆盖的概率视作成功。"""
from collections.abc import Iterable
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from math import fsum, isfinite
from pathlib import Path


@dataclass(frozen=True)
class Evidence:
    state: str
    pairs: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Branch:
    tokens: tuple[int, ...]
    mass: float
    state: str


@dataclass(frozen=True)
class Risk:
    collision_mass: float
    clear_mass: float
    unresolved: float
    upper_if_same_sampler: float
    warning: bool


def check_action(text: str, keep: int, part: str, *, config=None) -> Evidence:
    """前提是保留区已确认无碰撞。只接受一条完整的新零件动作。"""
    import bricknet as bn
    from verifier import inspect_assembly, load_config
    from verifier.topology import parse_model

    original = bn.parse_sample(text)
    if original.error or type(keep) is not int or not 0 < keep < len(original.tree.parts):
        raise ValueError("需要完整原车和非空回退位置")
    prefix = "".join(text.splitlines(keepends=True)[:2 * keep - 1])
    parsed = bn.parse_sample(prefix + part)
    if parsed.error or len(parsed.tree.parts) != keep + 1:
        return Evidence("unknown")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(parsed.tree))
    if bn.graph_to_ldr(bn.tree_to_graph(original.tree)).splitlines()[:keep] != ldr.splitlines()[:keep]:
        raise ValueError("新增动作改变了前缀")
    graph, status = parse_model(ldr)
    if status["status"] != "PASS":
        return Evidence("unknown")
    cfg = load_config(config) if config else load_config()
    checks = inspect_assembly(graph, cfg, 4).checks
    collisions = checks["static_collision"]
    pairs = {tuple(h["parts"]) for h in collisions["collisions"]}
    pairs.update(tuple(v) for v in checks["duplicates"]["pairs"])
    if any(keep not in pair for pair in pairs):
        raise ValueError("保留区已锁住冲突，应先重新选点")
    if pairs:
        return Evidence("collision", tuple(sorted(pairs)))
    return Evidence("unknown" if collisions["missing_meshes"] else "clear")


def expand(active, distributions, stop, decode, width):
    """向前展开一个 token。分布由调用方在实际温度、top-k、top-p 处理后传入。"""
    if type(width) is not int or width < 1:
        raise ValueError("展开宽度至少为 1")
    complete, pending = [], []
    for (prefix, prob), choices in zip(active, distributions, strict=True):
        choices = list(choices)
        if (not 0 <= prob <= 1 or any(not 0 <= v <= 1 for _, v in choices)
                or len({t for t, v in choices}) != len(choices)
                or fsum(v for t, v in choices) > 1 + 1e-6):
            raise ValueError("条件分布无效")
        for token, v in choices:
            if token in stop or not v:
                continue
            ids = prefix + (token,)
            text = decode(ids)
            first = text.find("\n")
            end = text.find("\n", first + 1) if first >= 0 else -1
            if end < 0:
                pending.append((ids, prob * v))
            else:
                complete.append((text[:end + 1], prob * v, ids))
    pending.sort(key=lambda item: (-item[1], item[0]))
    return complete, pending[:width]


def summarize(branches: Iterable[Branch]) -> Risk:
    """只对互斥的路径求和。解析异常、提前停止、截断和未展开质量均保留在未定部分。"""
    data = sorted(branches, key=lambda b: b.tokens)
    for i, b in enumerate(data):
        if (not b.tokens or any(type(t) is not int or t < 0 for t in b.tokens)
                or not isfinite(b.mass) or not 0 <= b.mass <= 1
                or b.state not in ("collision", "clear", "unknown")):
            raise ValueError("路径、概率或几何结果无效")
        if i and b.tokens[:len(data[i-1].tokens)] == data[i-1].tokens:
            raise ValueError("重复或相互包含的 token 路径不能重复计数")
    if fsum(b.mass for b in data) > 1 + 1e-6:
        raise ValueError("路径概率超过 1")
    blocked = min(1., fsum(b.mass for b in data if b.state == "collision"))
    clear = min(1 - blocked, fsum(b.mass for b in data if b.state == "clear"))
    return Risk(blocked, clear, max(0., 1 - blocked - clear), 1 - blocked, blocked >= .95)


def load_example(case):
    src = Path(__file__).with_name("first_action.example.jsonl")
    rows = [v for v in map(json.loads, src.read_text(encoding="utf-8").splitlines()) if v["case"] == case]
    if not rows:
        raise ValueError("示例中没有该原车")
    return rows


def replay(text, rows):
    digest = sha256(text.encode()).hexdigest()
    if (not rows or {r["original_sha256"] for r in rows} != {digest}
            or len({(r["case"], r["caption"], r["keep"]) for r in rows}) != 1):
        raise ValueError("前瞻输入与原车不匹配")
    return summarize(Branch(tuple(r["ids"]), r["mass"], check_action(text, r["keep"], r["part"]).state)
                     for r in rows)


if __name__ == "__main__":
    for case in ("n09-12203-0", "n10-12101-0"):
        src = Path(__file__).resolve().parents[1] / "tests" / "models" / (case + ".path")
        print(case, asdict(replay(src.read_text(encoding="utf-8"), load_example(case))))
