"""Two live axles with round Technic bearings and rigid wheel pairs, in LDU."""

from dataclasses import dataclass
from math import cos, radians, sin

I = (1, 0, 0, 0, 1, 0, 0, 0, 1)
ACROSS = (0, 0, -1, 0, 1, 0, 1, 0, 0)
FLIP = (-1, 0, 0, 0, 1, 0, 0, 0, -1)
# 3483 has 44 tread facets. Half a pitch puts the lowest facet flat
# instead of balancing the whole vehicle on four polygon vertices.
TREAD_ANGLE = 180 / 44
# Distance between the axle midpoint and a seated 3482 rim, in LDU.
RIM_OFFSET = {"32073": 31, "44294": 51}


@dataclass(frozen=True)
class Layout:
    plate: str
    bed: str
    bed_orientation: tuple
    spacers: tuple = ()
    turn: bool = False


def line(part, color, x, y, z, rotation=I):
    numbers = " ".join(f"{v:.12g}" if abs(v) > 1e-10 else "0" for v in (x, y, z, *rotation))
    return f"1 {color} {numbers} {part}.dat"


def _turn_wheel(rotation):
    a = radians(TREAD_ANGLE)
    x, y, z = rotation[:3], rotation[3:6], rotation[6:]
    return (
        tuple(cos(a) * u - sin(a) * v for u, v in zip(x, y))
        + tuple(sin(a) * u + cos(a) * v for u, v in zip(x, y))
        + z
    )


def axles(x, y, z, layout, *, flat=False, wide=False, wheelbase=80, color=72):
    """Build a narrow retrofit or a four-stud-wide platform on a 4/6-stud wheelbase."""
    if wheelbase not in (80, 120) or not wide and wheelbase != 80:
        raise ValueError("不支持的轮距与轴距组合")
    pieces = []

    def add(part, color, dx, dy, dz, rotation=I):
        if flat and part in (32073, 44294, 3482, 3483):
            # Rotate the complete axle (including both hubs) in its free bearings.
            rotation = _turn_wheel(rotation)
        if layout.turn:
            dx, dz = -dz, dx
            rotation = tuple(-v for v in rotation[6:]) + rotation[3:6] + rotation[:3]
        pieces.append(line(part, color, x + dx, y + dy, z + dz, rotation))

    for part, height in layout.spacers:
        add(part, 0 if layout.turn else 71, 0, 0, 0)
        y += height
    shaft = 44294 if wide else 32073
    offset = RIM_OFFSET[str(shaft)]
    centers = (-wheelbase // 2, wheelbase // 2)
    add(3034 if wheelbase == 120 else 3795, 72, 0, 24, 0)
    for dx in centers:
        for dz in (-30, -10, 10, 30) if wide else (-10, 10):
            add(3700, color if abs(dz) == 30 else 72, dx, 0, dz)
        add(shaft, 7, dx, 10, 0, ACROSS)
        add(3482, 71, dx, 10, -offset, FLIP)
        add(3482, 71, dx, 10, offset)
    for dx in centers:
        add(3483, 0, dx, 10, -offset, FLIP)
        add(3483, 0, dx, 10, offset)
    return pieces
