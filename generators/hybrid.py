"""Keep the two axles fixed. Ask BrickNet for a stud-connected upper body only.

The generator may reject a sample. The normal external verifier alone decides
whether an assembled car passes. No completed reference body is substituted.
"""

from collections import Counter
import re

from requirements_parser import PALETTE, normalize_color
from .bricknet import BrickNetSampler, _draw
from .builder import Vehicle, describe

BODY_CAP = 1536
MIN_BODY = 4
STYLE = {
    "car": "small {color} car with a front hood, a clear windshield, a cab and a roof",
    "police": "{color} police car with a red and blue light bar",
    "kart": "small {color} go-kart with a steering wheel",
    "pickup": "{color} pickup truck with a windshield, an open cargo bed",
    "sport": "small {color} sports car with a black rear spoiler",
}


def prepare(prompt, seed, color=None):
    """Generate just the base plate prefix. Keep the user's original prompt for scoring."""
    import bricknet as bn

    kind, requested = describe(prompt)
    color = normalize_color(color) if color else requested
    if color not in PALETTE:
        raise ValueError("混合生成仅支持红、黄、蓝、绿、黑、白、灰、橙")
    v = Vehicle(kind, color, seed)
    v.deck()
    deck = v.parts[-1]
    prefix = bn.serialize_tree(bn.sample_tree(bn.parse_ldr(deck), method="bfs", seed=0))
    if not prompt.isascii():
        note = STYLE[kind].format(color=color)
        note = ("An " if note[0] in "aeiou" else "A ") + note
    else:
        # Remove the wheel-count clause only. Preserve body details where possible.
        note = re.sub(
            r"(?i)(?:\.\s*it has|[, ]+(?:with|on|and))\s+(?:four|4)(?:\s+(?:black|rubber))*"
            r"\s+(?:wheels|tyres|tires)\b(?:\s+(?:mounted )?on two (?:parallel )?axles(?:, two in front and two in the rear)?)?",
            "",
            " ".join(prompt.split()),
        ).strip(" .,\n")
        if requested != color:
            note = re.sub(rf"(?i)\b{requested}\b", color, note, count=1)
    article = "an" if color[0] in "aeiou" else "a"
    caption = note + f". The body is mounted on {article} {color} plate, with a flat base."
    return dict(
        kind=kind,
        color=color,
        variant=v.variant,
        wheelbase_ldu=v.wheelbase,
        prefix=prefix,
        caption=caption,
        base="\n".join(v.parts) + "\n",
    )


def _fixture_conflict(data, pid, stem, mat):
    """Keep the preinstalled driver's controls and open cargo space clear during continuation."""
    if data["kind"] == "kart":
        from requirements_parser.details import SEATS, STEERING

        if data.get("requested_seats") and stem in SEATS:
            return "seat_limit"
        if stem in STEERING:
            return "steering_limit"
    if data["kind"] == "pickup":
        from bricknet.collision import _bounds, _world_aabb

        # The upright preinstalled walls bound an 80 x 40 LDU opening. Reserve a
        # slightly smaller vertical column above the floor, allowing edge studs.
        lo, hi = _world_aabb(*_bounds(pid), mat)
        if hi[0] > -76 and lo[0] < -4 and hi[2] > -16 and lo[2] < 16 and lo[1] < -84:
            return "cargo_space"
    return None


def _attach(data, tree):
    """Place in original order and prune a branch if its attachment was rejected."""
    import bricknet as bn
    from bricknet.collision import CollisionScene, data_dir
    from verifier import load_config
    from verifier.mesh_paths import mesh_paths
    from verifier.topology import TWIN_HOLDERS

    current = bn.parse_ldr(data["base"])
    body = bn.tree_to_graph(tree)
    mats = bn.decode_graph(body)
    deck = current.transforms[-1]
    catalog = bn.load_catalog()
    reasons = Counter()
    accepted = {0}
    fixed = data.get("fixed", 0)
    assembled = data["base"].splitlines()
    placed = []
    meshes = data_dir() / "cvx"
    # Conservative proposal filter only. The verifier recomputes every contact and joint.
    with mesh_paths(), CollisionScene(tau=load_config()["static_tolerance_ldu"]) as scene:
        for pid, mat in zip(current.part_ids, current.transforms, strict=True):
            if not (meshes / f"{catalog.id_to_stem[pid]}.cvx.obj").is_file():
                raise FileNotFoundError(f"缺少底盘碰撞网格 {catalog.id_to_stem[pid]}")
            scene.add(pid, mat)
        for i, edge in enumerate(tree.edges, 1):
            pid = body.part_ids[i]
            stem, name = catalog.id_to_stem[pid], catalog.id_to_name[pid]
            mat = deck @ mats[i]
            x, y, z = mat[:3, 3]
            if edge.parent not in accepted:
                reasons["orphan"] += 1
            elif not isinstance(edge, bn.StudEdge):
                reasons["joint"] += 1
            elif (
                stem in TWIN_HOLDERS
                or name.startswith(("tyre ", "wheel ", "technic axle "))
                or "wheel pins" in name
                or "wheel holder" in name
            ):
                reasons["running_gear"] += 1
            elif y >= deck[1, 3] - 0.01:
                reasons["underside"] += 1
            elif abs(x) > 110 or abs(z) > 51 or y < -180:
                reasons["outside"] += 1
            elif not (meshes / (stem + ".cvx.obj")).is_file():
                reasons["mesh"] += 1
            elif fixed and i > fixed and (conflict := _fixture_conflict(data, pid, stem, mat)):
                reasons[conflict] += 1
            elif scene.check(pid, mat, first_only=True):
                reasons["collision"] += 1
            else:
                accepted.add(i)
                placed.append(i)
                scene.add(pid, mat)
                numbers = " ".join(f"{round(v, 6) + 0.0:.12g}" for v in [x, y, z, *mat[:3, :3].flat])
                assembled.append(f"1 {body.colors[i]} {numbers} {stem}.dat")
    return "\n".join(assembled) + "\n", placed, dict(reasons)


def assemble(data, raw):
    import bricknet as bn

    out = dict(
        tokens=raw["tokens"],
        truncated=raw["truncated"],
        body=dict(caption=data["caption"], prefix=data["prefix"], continuation=raw["continuation"]),
        design={k: data[k] for k in ("kind", "color", "variant", "wheelbase_ldu")},
    )
    fixed = data.get("fixed", 0)
    if fixed:
        out["design"]["fixed"] = fixed
    if raw["truncated"]:
        return dict(out, rejected="NO_EOS")
    parsed = bn.parse_sample(data["prefix"] + raw["continuation"])
    if parsed.error or not parsed.tree.parts:
        return dict(out, rejected="INVALID_SEQUENCE")
    try:
        ldr, placed, reasons = _attach(data, parsed.tree)
    except (IndexError, ValueError, KeyError):
        return dict(out, rejected="INVALID_SEQUENCE")
    if placed[:fixed] != list(range(1, fixed + 1)):
        raise ValueError("指定的预装部件未能原样装入，不能按混合车身接收")
    placed = placed[fixed:]
    out["body"]["placed"] = placed
    out["design"].update(proposed=len(parsed.tree.edges) - fixed, attached=len(placed), filtered=reasons)
    if len(placed) < MIN_BODY:
        return dict(out, rejected="INSUFFICIENT_BODY")
    return dict(out, ldr=ldr)


class Hybrid(BrickNetSampler):
    supports_prefix = False
    full_cap = BODY_CAP

    def __init__(self, weights=None, color=None):
        super().__init__(weights)
        self.color = color
        # Rollback evidence from free BrickNet draws does not apply to this distribution.
        self.identity = f"hybrid-v1-{color or 'auto'}-" + self.identity

    def sample_body(self, data, seed):
        item = dict(base=data["caption"] + "\n" + data["prefix"], forced="")
        return _draw(*self._loaded(), [item], seed, cap=self.full_cap)[0]

    def __call__(self, prompt, prefix, seed):
        if prefix:
            raise ValueError("混合生成不支持序列回滚，请使用补采样")
        data = prepare(prompt, seed, self.color)
        return assemble(data, self.sample_body(data, seed))
