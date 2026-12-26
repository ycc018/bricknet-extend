"""Condition BrickNet on a small, explicit group of vehicle parts in addition to the chassis."""

import re
from requirements_parser import PALETTE
from requirements_parser.details import roof_color, seat_count

from .hybrid import prepare as bare, assemble, Hybrid


def _fixture(kind, color, seed, seats=1, roof=None):
    from generators.builder import Vehicle, ACROSS, BACK

    v = Vehicle(kind, color, seed)
    v.deck()
    deck = len(v.parts) - 1
    if kind == "kart":
        for z in (-20, 20) if seats == 2 else (0,):
            v.add(4079, -20, -64, z, ACROSS, color=0)
        v.add("3829c01", 10, -64, -20 if seats == 2 else 0, ACROSS, color=0)
    elif kind == "sport":
        v.add(3710, -90, -64, 0, ACROSS)
        for z in (-30, 30):
            v.add(3005, -90, -88, z, color=0)
        v.add(3666, -90, -96, 0, ACROSS, color=0)
        v.add(2431, -90, -104, 0, ACROSS, color=0)
    elif kind == "pickup":
        for x in (-60, -20, 20):
            v.add(3001, x, -80, 0, ACROSS)
        v.add(3010, -90, -80, 0, ACROSS)
        for x in (-90, 10):
            v.add(3010, x, -104, 0, ACROSS)
        for z in (-30, 30):
            v.add(3010, -40, -104, z)
        v.add(30841, 30, -112, 0, ACROSS, color=47)
    else:
        for x in (-40, 0):
            v.add(3001, x, -80, 0, ACROSS)
        v.add(30841, 10, -112, 0, ACROSS, color=47)
        v.add(30841, -30, -112, 0, BACK, color=47)
        v.add(3010, -10, -104, 0, ACROSS)
        v.add(3710, -10, -112, 0, ACROSS)
        for z in (-20, 20):
            v.add(3021, -10, -120, z, color=PALETTE[roof] if roof else None)
        if roof and kind == "car":
            for z in (-20, 20):
                v.add(26603, -10, -128, z, color=PALETTE[roof])
        if kind == "police":
            for z, c in ((-20, 36), (20, 1)):
                v.add("3023b", -10, -128, z, ACROSS, color=c)
                v.add("3069b", -10, -136, z, ACROSS, color=c)
    return v.parts[deck:]


def prepare(prompt, seed, color=None):
    import bricknet as bn

    text = prompt.lower().replace("–", "-").replace("‑", "-")
    if re.search(
        r"\b(?:no|without|except|not)\b|不要|去掉|没有|不带|不含|无需|无(?:座|尾翼|方向盘|挡风玻璃)", text
    ):
        raise ValueError("预装部件模式不支持否定描述，请用自由生成或普通混合生成")
    data = bare(prompt, seed, color)
    kind = data["kind"]
    count = seat_count(text) if kind == "kart" else None
    if count is not None and count not in (1, 2):
        raise ValueError("预装卡丁车支持单座或双座")
    if count == 2 and not prompt.isascii():
        data["caption"] = data["caption"].replace("go-kart", "two-seat go-kart")
    roof = roof_color(text)
    parts = _fixture(kind, data["color"], seed, seats=count or 1, roof=roof)
    tree = bn.sample_tree(bn.parse_ldr("\n".join(parts)), method="bfs", seed=0)
    if len(tree.parts) != len(parts):
        raise ValueError("预装部件未完全接入底板")
    data.update(prefix=bn.serialize_tree(tree), fixed=len(parts) - 1)
    if kind == "kart" and count is not None:
        data["requested_seats"] = count
    return data


class Guided(Hybrid):
    def __init__(self, weights=None, color=None):
        super().__init__(weights, color=color)
        self.identity = "guided-v2-" + self.identity

    def __call__(self, prompt, prefix, seed):
        if prefix:
            raise ValueError("预装部件模式不支持回滚，请整车补采样")
        data = prepare(prompt, seed, self.color)
        return assemble(data, self.sample_body(data, seed))
