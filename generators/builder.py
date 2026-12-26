"""Deterministic four-wheel construction grammar, separate from neural sampling.

Coordinates follow LDraw (+Y down). One stud = 20 LDU, one plate = 8 LDU.
A build is only a proposal. The normal verifier makes every acceptance decision.
"""

import re

from assembly.axles import ACROSS, I, Layout, axles, line
from requirements_parser import PALETTE, body_color, normalize_color
from requirements_parser.details import roof_color, seat_count

BACK = (0, 0, 1, 0, 1, 0, -1, 0, 0)
FRONT_STUD = (0, -1, 0, 0, 0, -1, 1, 0, 0)
BACK_STUD = (0, 1, 0, 0, 0, -1, -1, 0, 0)
NAMES = {"car": "小轿车", "kart": "卡丁车", "pickup": "皮卡", "police": "警车", "sport": "跑车"}
DEFAULT = dict(car="red", kart="blue", pickup="yellow", police="white", sport="orange")
KINDS = [
    ("police", r"\bpolice\b|警车"),
    ("kart", r"\b(?:go[- ]?)?kart\b|卡丁车|开放式座舱|open cockpit"),
    ("pickup", r"\b(?:pick[- ]?up|truck)\b|卡车|货车|皮卡"),
    ("sport", r"\b(?:sport[s]?|race|racing)\s*car\b|跑车|赛车"),
    ("car", r"\b(?:car|sedan|vehicle|automobile)\b|(?:小|汽|轿|四轮|积木|乐高)车"),
]


def describe(prompt):
    text = prompt.strip().lower()
    if re.search(
        r"(?:无|没有|不要|去掉)(?:任何|全部)?(?:车?轮(?:子|胎)?)|\b(?:no|without) (?:any )?(?:wheels?|tyres?|tires?)\b",
        text,
    ):
        raise ValueError("结构化生成只支持四轮车")
    for num in re.findall(
        r"(\d+|[一二三四五六七八九十两]+|\b(?:one|two|three|four|five|six|seven|eight|nine|ten))"
        r"[-\s]*(?:个|只)?(?:black |rubber |黑色?的?|橡胶)*(?:wheels?|tires?|tyres?|车?轮)",
        text,
    ):
        if num not in ("四", "4", "four"):
            raise ValueError("结构化生成只支持四轮车")
    for kind, pattern in KINDS:
        if re.search(pattern, text):
            return kind, body_color(text) or DEFAULT[kind]
    raise ValueError("结构化生成支持小轿车、跑车、警车、卡丁车和皮卡，请在描述里写明车型")


class Vehicle:
    def __init__(self, kind, color, seed, *, seats=1, roof=None):
        self.kind = kind
        self.seats = seats
        self.roof = roof
        self.paint = PALETTE[color]
        self.trim = 0 if self.paint != 0 else 71
        self.variant = seed % 2
        self.wheelbase = 80 if self.variant else 120
        self.parts = axles(
            0, -48, 0, Layout("", "", I), flat=True, wide=True, wheelbase=self.wheelbase, color=self.paint
        )

    def add(self, part, x, y, z, frame=I, *, color=None):
        self.parts.append(line(part, self.paint if color is None else color, x, y, z, frame))

    def deck(self):
        self.add(3030 if self.kind in ("pickup", "sport") else 3035, 0, -56, 0)

    def fascia(self, span):
        self.add(30414, -span, -80, 0, BACK)
        self.add(30414, span, -80, 0, ACROSS)
        for z in (-30, 30):
            self.add(98138 if not self.variant else "3070b", span + 18, -70, z, FRONT_STUD, color=46)
            self.add("3070b" if not self.variant else 98138, -span - 18, -70, z, BACK_STUD, color=36)
        self.add("2412b", span + 18, -70, 0, FRONT_STUD, color=self.trim)
        self.add("3069b", -span - 18, -70, 0, BACK_STUD, color=15)

    def cabin(self):
        for x in (-40, 0, 40):
            self.add(3001, x, -80, 0, ACROSS)
        self.add(30841, 10, -112, 0, ACROSS, color=47)
        self.add(30841, -30, -112, 0, BACK, color=47)
        self.add(3010, -10, -104, 0, ACROSS)
        self.add(3710, -10, -112, 0, ACROSS)
        for z in (-20, 20):
            self.add(3021, -10, -120, z)
            self.add("3068b", 60, -88, z)
        self.add(2431, -70, -88, 0, ACROSS)
        if self.kind == "police":
            for x in (-30, 10):
                self.add(2431, x, -128, 0, ACROSS)
            for z, color in ((-20, 36), (20, 1)):
                self.add("3023b", -10, -128, z, ACROSS, color=color)
                self.add("3069b", -10, -136, z, ACROSS, color=color)
        else:
            for z in (-20, 20):
                self.add(26603, -10, -128, z, color=PALETTE[self.roof] if self.roof else None)

    def sport(self):
        self.add(3297, 50, -80, 0, ACROSS)
        self.add(30414, -90, -80, 0, BACK)
        for z in (-30, 30):
            self.add("3070b", -108, -70, z, BACK_STUD, color=36)
            self.add("3070b", 50, -88, z, color=46)
        self.add("3069b", 50, -88, 0, ACROSS, color=0)
        for x in (-60, -20, 20):
            self.add(3001, x, -80, 0, ACROSS)
        self.add(81911, 10, -80, 0, ACROSS, color=47)
        self.add(81911, -30, -80, 0, BACK, color=47)
        self.add(3010, -10, -104, 0, ACROSS)
        self.add(2431, -10, -112, 0, ACROSS)
        for z in (-20, 20):
            self.add("3069b", -70, -88, z, ACROSS)
        self.add(3710, -90, -88, 0, ACROSS)
        for z in (-30, 30):
            self.add(3024, -90, -96, z, color=0)
        self.add(3666, -90, -104, 0, ACROSS, color=0)
        self.add(2431, -90, -112, 0, ACROSS, color=0)

    def cockpit(self):
        twin = self.seats == 2
        for z in (-20, 20) if twin else (0,):
            self.add(4079, -20, -64, z, ACROSS, color=0)
        self.add("3829c01", 10, -64, -20 if twin else 0, ACROSS, color=0)
        if twin:
            # Both seats use the full width of the deck. Keep the raised side rails off.
            self.add(3024, 10, -64, 10)
            self.add(3024, 10, -64, 30)
            self.add("3069b", 10, -72, 20, ACROSS)
        self.add(3298 if self.variant else "3298p54", 30, -80, 0, ACROSS)
        self.add("3069b", 30, -88, 0, ACROSS)
        for z in (-30, 30):
            if twin:
                self.add(3005, 30, -80, z)
                self.add("3070b", 30, -88, z, color=46)
            else:
                self.add(3710, 0, -64, z)
                self.add("4865b", 0, -88, z)
                self.add("3070b", 30, -72, z, color=0)
                self.add("3070b", -30, -72, z, color=0)
            self.add("3069b", 60, -64, z)
        self.add(3020, -60, -64, 0, ACROSS)
        self.add(3710, -70, -72, 0, ACROSS)
        for z in (-30, 30):
            self.add(3005, -70, -96, z, color=0)
            if not twin:
                self.add("3070b", -50, -72, z, color=36)
        self.add(3666, -70, -104, 0, ACROSS, color=0)
        self.add(2431, -70, -112, 0, ACROSS)
        for z in (-50, 50):
            self.add("3070b", -70, -112, z, color=36 if twin else 0)

    def pickup(self):
        for x in (-60, -20, 20, 60):
            self.add(3001, x, -80, 0, ACROSS)
        # Open three-stud cargo bay and a glazed, two-row cab.
        self.add(3010, -90, -104, 0, ACROSS)
        for z in (-30, 30):
            self.add(3010, -40, -104, z)
            self.add(2431, -40, -112, z)
        self.add(3010, 10, -104, 0, ACROSS)
        self.add(3710, 10, -112, 0, ACROSS)
        self.add(30841, 30, -112, 0, ACROSS, color=47)
        self.add(3020, 20, -120, 0, ACROSS)
        for z in (-20, 20):
            self.add("3068b", 80, -88, z)
        self.add(2431, -90, -112, 0, ACROSS)
        self.add(87079, 20, -128, 0, ACROSS)

    def build(self):
        self.deck()
        if self.kind == "kart":
            self.cockpit()
        elif self.kind == "sport":
            self.sport()
        else:
            self.fascia(90 if self.kind == "pickup" else 70)
            if self.kind == "pickup":
                self.pickup()
            else:
                self.cabin()
        return "\n".join(self.parts) + "\n"


class Builder:
    identity = "parametric-builder-v3"
    supports_prefix = False
    full_cap = 0

    def __init__(self, color=None):
        self.color = normalize_color(color) if color else None

    def __call__(self, prompt, prefix, seed):
        if prefix:
            raise ValueError("结构化生成只创建完整模型，不支持前缀续写")
        kind, color = describe(prompt)
        color = self.color or color
        if color not in PALETTE:
            raise ValueError("结构化生成不支持该主色")
        seats = seat_count(prompt.lower()) if kind == "kart" else None
        if seats is not None and seats not in (1, 2):
            raise ValueError("结构化卡丁车支持单座或双座")
        roof = roof_color(prompt) if kind == "car" else None
        vehicle = Vehicle(kind, color, seed, seats=seats or 1, roof=roof)
        design = dict(kind=kind, color=color, variant=vehicle.variant, wheelbase_ldu=vehicle.wheelbase)
        if kind == "kart":
            design["seats"] = vehicle.seats
        if roof:
            design["roof"] = roof
        return dict(
            ldr=vehicle.build(),
            tokens=0,
            truncated=False,
            design=design,
        )


def create(*, weights=None):
    return Builder()
