"""按装配图纸构造几何对照，不调用验证器，也不读取其配置或预测。"""

import numpy as np
from scipy.spatial.transform import Rotation


def rotate(axis, angle):
    return Rotation.from_euler(axis, angle, degrees=True).as_matrix()


def part(stem, x, y, z, rotation=np.eye(3)):
    pose = " ".join(f"{v:.9f}" for v in (x, y, z, *rotation.flat))
    return f"1 7 {pose} {stem}.dat"


SHAFT = rotate("y", -90)


def cases(split):
    """每个样本只指定一个主检目标。几何可疑但无法确认失效的样本单列。"""
    dev = split == "dev"
    rows = []

    def add(family, name, status, target, parts, wheels=None):
        rows.append(dict(id=f"{family}-{name}", family=family, split=split,
                         expected=status, target=target, wheels=wheels, ldr="\n".join(parts) + "\n"))

    # 两种不同跨度、底板、轴、支撑和轴套。长度均为 LDU。
    if dev:
        rig, plate, support, z, axle, half, bush, width = "compact", "3022", "3700", 10, "32073", 49.5, "32123b", 5
    else:
        rig, plate, support, z, axle, half, bush, width = "wide", "3031", "3701", 30, "3707", 77.5, "3713", 10
    base = [part(plate, 0, 0, 0), part(support, 0, -24, -z), part(support, 0, -24, z)]
    shaft = part(axle, 0, -14, 0, SHAFT)
    end = z + 10 + width + 1
    left = part(bush, 0, -14, -end)
    right = part(bush, 0, -14, end)
    normal = base + [shaft, left, right]
    add(rig, "nominal", "PASS", "free", normal)
    add(rig, "quarter", "PASS", "free", normal[:-1] + [part(bush, 0, -14, end, rotate("z", 90))])
    add(rig, "one-side", "FAIL", "SUPPORT_LOST", normal[:-1])
    add(rig, "other-side", "FAIL", "SUPPORT_LOST", normal[:-2] + [right])
    add(rig, "bare", "FAIL", "SUPPORT_LOST", normal[:-2])
    locked = part("32064b" if dev else "32064a", 0, -24, z)
    add(rig, "locked", "FAIL", "AXIS_LOCKED", base[:2] + [locked] + normal[3:])
    add(rig, "disconnected", "FAIL", "connectivity", normal + [part("3024", 160, 0, 0)])
    add(rig, "duplicate", "FAIL", "duplicates", normal + [left])
    add(rig, "missing-part", "UNKNOWN", "UNSUPPORTED_PART", normal + [part("unlisted", 0, 0, 0)])
    for offset in ([0.8, 1.6] if dev else [-0.9, -1.7]):
        add(rig, f"bearing-{offset}", "FAIL", "AXIS_MISALIGNED",
            base[:2] + [part(support, offset, -24, z)] + normal[3:])
        add(rig, f"radial-{offset}", "FAIL", "CROSS_MISALIGNED",
            normal[:-1] + [part(bush, offset, -14, end)])
    for axis in ("x", "z"):
        for angle in ([2, 4] if dev else [-2.5, -5]):
            add(rig, f"{axis}-{angle}", "FAIL", "CROSS_MISALIGNED",
                normal[:-1] + [part(bush, 0, -14, end, rotate(axis, angle))])
    # 只平移车轴，固定轴套位置。右端进入孔内的长度为指定的 engagement。
    for engagement in ([1.5, 3] if dev else [2, 4.5]):
        shifted = part(axle, 0, -14, end - width + engagement - half, SHAFT)
        add(rig, f"shallow-{engagement}", "UNKNOWN", "CROSS_SHALLOW", base + [shifted, left, right])
    for gap in ([0.5, 2, 6, 9] if dev else [0.75, 2.25, 7, 10]):
        stop = part(bush, 0, -14, end - 1 + gap)
        if gap < 3:
            add(rig, f"gap-{gap}", "PASS", "free", normal[:-1] + [stop])
        else:
            add(rig, f"gap-{gap}", "UNKNOWN", "EXCESSIVE_AXIAL_PLAY", normal[:-1] + [stop])

    # 两块同高平板的相邻直侧壁。中心距比板宽少多少，侧壁即重叠多少。
    cap, size = ("3024", 20) if dev else ("3023b", 40)
    for overlap in ([0, 0.75, 1.25, 2] if dev else [0, 0.8, 1.4, 2.25]):
        caps = [part(cap, -size / 2, -32, z), part(cap, size / 2 - overlap, -32, z)]
        add(rig, f"wall-{overlap}", "FAIL" if overlap else "PASS",
            "static_collision" if overlap else "free", normal + caps)

    # 短底板避开转臂，长底板侵入扫掠区。相位同时作用于整根轴和两端。
    beam, thickness = ("60483", 10) if dev else ("6632", 5)
    long_base = part("3020", 0, 0, 0, SHAFT) if dev else part("3958", 0, 0, 0)
    for phase in ([0, 37, -61, 180] if dev else [11, 49, -32, 173]):
        R = rotate("z", phase)
        moving = [part(axle, 0, -14, 0, R @ SHAFT), part(bush, 0, -14, -end, R),
                  part(beam, 0, -14, z + 11 + thickness, R @ rotate("x", 90))]
        add(beam, f"clear-{phase}", "PASS", "free", base + moving)
        reason = "INITIAL_INTERFERENCE" if phase > 150 else "ROTATION_BLOCKED"
        add(beam, f"blocked-{phase}", "FAIL", reason, [long_base] + base[1:] + moving)

    # 单轴单支撑对照，与上面的双支撑结构分开。
    single, rod, collar, radius = ("3701", "4519", "3713", 21) if dev else ("6541", "32062", "32123b", 16)
    single_parts = [part(single, 0, -24, 0), part(rod, 0, -14, 0, SHAFT),
                    part(collar, 0, -14, -radius), part(collar, 0, -14, radius)]
    add(f"single{single}", "complete", "PASS", "free", single_parts)
    add(f"single{single}", "open", "FAIL", "SUPPORT_LOST", single_parts[:-1])

    # 两根独立车轴。留出组改用横跨两根车轴的共用支承梁与窄轮。
    if dev:
        chassis, track, wheel, rod, axle_x = [part("3795", 0, 0, 0)], 31, "3482", "32073", 40
        for x in (-axle_x, axle_x):
            chassis.extend(part("3700", x, -24, pos) for pos in (-10, 10))
    else:
        chassis, track, wheel, rod, axle_x = [part("3035", 0, 0, 0)], 47, "47576", "3706", 60
        chassis.extend(part("3702", 0, -24, pos) for pos in (-30, 30))
    for x in (-axle_x, axle_x):
        chassis.extend([part(rod, x, -14, 0, SHAFT), part(wheel, x, -14, -track, rotate("y", 180)),
                        part(wheel, x, -14, track)])
    add(wheel, "four", "PASS", "two_axles", chassis, 4)
    add(wheel, "wrong-count", "FAIL", "wheel_count", chassis, 3)
    add(wheel, "missing", "FAIL", "SUPPORT_LOST", chassis[:-1], 3)
    add(wheel, "loose", "UNKNOWN", "EXCESSIVE_AXIAL_PLAY",
        chassis[:-1] + [part(wheel, axle_x, -14, track + 6)], 4)
    add(wheel, "skew", "FAIL", "CROSS_MISALIGNED",
        chassis[:-1] + [part(wheel, axle_x, -14, track, rotate("x", 4))], 4)

    # 同向轮销的有效长度为 11。装入有效段的侧面只能说明就位，不证明防脱。
    pins = ([("4600", "4624", 22, 8, 10), ("6157", "6014a", 32, 8, 9)] if dev else
            [("2926", "30027a", 42, 10, 8), ("2441", "34337", 22, 8, 10)])
    for holder, rim, root, inset, length in pins:
        for gap in (0, (11 - length) / 2, 11 - length, 12 - length, 13 - length):
            side = 1 if dev else -1
            clip = [part(holder, 0, 0, 0), part(rim, side * (root + inset + gap), 5,
                                              50 if holder == "2441" else 0, rotate("y", -90 * side))]
            if gap + length <= 11:
                add(holder, f"seat-{gap}", "UNKNOWN", "CLIP_RETENTION_UNVERIFIED", clip, 1)
            else:
                add(holder, f"outside-{gap}", "FAIL", "CLIP_NOT_SEATED", clip, 1)
    return rows
