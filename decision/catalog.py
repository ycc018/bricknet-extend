"""Executable diagnostic index. A match suggests an edit, never bypasses a check."""

from dataclasses import dataclass

OPERATORS = {
    "REPLACE_TYRE": "更换轮胎",
    "MOVE_SUPPORT": "移动轮组支座",
    "MOVE_GUARD": "移动挡泥板",
    "REMOVE_GUARD": "移除获准的挡泥板",
    "MOVE_OBSTACLE": "移动障碍件",
    "DEDUPLICATE": "去掉重复占位件",
    "RESEAT_PANELS": "按支撑面重新安装斜面件",
    "REPLACE_BEARING": "把锁轴的十字孔支承更换为圆孔支承",
    "ADD_WHEEL": "按同侧轮组补齐缺轮",
    "ADD_TYRE": "给空轮毂补胎",
}
ACTIONS = {**OPERATORS, "REFIT_AXLES": "把轮架改为双通轴", "PAINT_BODY": "按要求调整车身主色"}


@dataclass(frozen=True)
class Rule:
    title: str
    advice: str
    actions: tuple = ()


RULES = {
    "A1": Rule("装配记录无效", "检查记录字段和位姿，再重新导出模型"),
    "A2": Rule("零件未连成整体", "核对独立分量与底板的实际连接"),
    "A3": Rule("重复放置", "只有颜色、型号与位姿都相同的记录才可去重", ("DEDUPLICATE",)),
    "A4a": Rule("轮胎相碰", "比较换胎与调整轴距后的间隙", ("REPLACE_TYRE", "MOVE_SUPPORT")),
    "A4b": Rule("轮胎碰挡泥板", "先查整圈净空，再考虑移动挡泥板", ("MOVE_GUARD", "REPLACE_TYRE")),
    "A4c": Rule("挡泥板碰车身", "仅允许拆除已经授权的末端件", ("MOVE_GUARD", "REMOVE_GUARD")),
    "A4d": Rule("其他零件穿插", "检查重复出现的碰撞端点和支撑面", ("MOVE_OBSTACLE", "RESEAT_PANELS")),
    "A4e": Rule("轮毂相碰", "区分同轴间距与相邻轴间距", ("MOVE_SUPPORT",)),
    "A4f": Rule("轮胎碰其他部件", "检查车身遮挡及同接口小胎", ("MOVE_OBSTACLE", "REPLACE_TYRE")),
    "B1": Rule("轮位数不符", "仅在另一根轴有同侧样本时补齐缺轮", ("ADD_WHEEL",)),
    "B2": Rule("支承不同轴", "核对轴线方向、支座间距及偏移", ("MOVE_SUPPORT",)),
    "B3": Rule("十字配合错位", "检查孔轴方向、扭转角和插入深度", ("REPLACE_BEARING",)),
    "B4": Rule("卡扣未就位", "核对轮销套入区间"),
    "C1": Rule("无可识别转轴", "补充支承或修改轴组连接"),
    "C2": Rule("转轴被锁死", "沿固定路径查找误用的十字孔支承", ("REPLACE_BEARING",)),
    "C3": Rule("旋转途中受阻", "依据首个受阻角核对障碍件", ("MOVE_OBSTACLE", "MOVE_GUARD")),
    "C4": Rule("轴向失去支承", "检查两端限位及缺失的轮组", ("ADD_WHEEL",)),
    "D1a": Rule("车身倾覆", "核对装配基准和重心位置"),
    "D1b": Rule("放稳后倾角过大", "核对两轴高度及轮胎半径，空轮毂接地也可能使其他轮位悬空", ("ADD_TYRE",)),
    "D1c": Rule("重心超出支撑区", "调整承重件位置或扩大支撑区"),
    "D2": Rule("车轮悬空", "先确认接触面是轮毂还是轮胎", ("ADD_TYRE",)),
    "D3a": Rule("车身触地", "查找先于轮胎触地的零件"),
    "D3b": Rule("离地间隙不足", "将底盘最低点与轮胎最低点比较"),
    "D3c": Rule("推行时底盘触地", "检查推行阶段的动态净空"),
    "D4a": Rule("推行时轮子不转", "核对轮组的转动自由度"),
    "D4b": Rule("轮面打滑", "比较轮面滚动弧长和车身位移"),
    "D4c": Rule("前进距离不足", "检查阻挡和滑移，再做推行复验"),
    "D4d": Rule("滚动方向不一致", "核对前后轴是否平行"),
    "D4e": Rule("推行中姿态失稳", "检查轮距与行驶中的姿态"),
    "D5": Rule("直行偏移或偏航", "分别核对偏航角与横向位移"),
}

DYNAMIC = {
    "OVERTURNED": "D1a",
    "EXCESSIVE_TILT": "D1b",
    "COM_OUTSIDE_SUPPORT": "D1c",
    "WHEEL_LIFTED": "D2",
    "CHASSIS_GROUNDED": "D3a",
    "BODY_GROUNDED": "D3a",
    "CHASSIS_CONTACT": "D3a",
    "LOW_CLEARANCE": "D3b",
    "ROLL_CHASSIS_CONTACT": "D3c",
    "WHEEL_NOT_TURNING": "D4a",
    "WHEEL_SLIP": "D4b",
    "ROLL_TOO_SHORT": "D4c",
    "ROLL_AXES_MISALIGNED": "D4d",
    "ROLL_UNSTABLE": "D4e",
    "LATERAL_DRIFT": "D5",
    "YAW_EXCEEDED": "D5",
    "YAW_DRIFT": "D5",
    "DEVIATION": "D5",
}


def contact_category(tyres, guards, rims):
    if tyres == 2:
        return "A4a"
    if guards:
        return "A4b" if tyres else "A4c"
    if rims == 2:
        return "A4e"
    return "A4f" if tyres else "A4d"


def _contact(sources):
    pair = next(
        (s["evidence"]["models"] for s in sources if isinstance(s.get("evidence", {}).get("models"), list)),
        [],
    )
    if len(pair) != 2 or not all(isinstance(x, str) for x in pair):
        return None
    try:
        import bricknet as bn

        parts = bn.load_catalog()
        names = [parts.id_to_name[parts.stem_to_id[stem]] for stem in pair]
    except (ImportError, OSError, KeyError):
        return None
    return contact_category(
        sum(s.startswith("tyre ") for s in names),
        sum(s.startswith("car mudguard ") for s in names),
        sum(s.startswith("wheel rim ") and "tyre" not in s for s in names),
    )


def diagnostics(findings, report):
    """Annotate external failures; keep unknown evidence and preferences out of the tally."""
    rows = []
    for finding in findings:
        sources = finding["sources"]
        if not sources:
            continue
        root = finding["category"]
        rule = DYNAMIC.get(sources[0]["code"], root)
        if root == "A4":
            rule = _contact(sources)
        if rule in RULES:
            rows.append((rule, finding["parts"]))
    # In straight_roll a vehicle-level failure can coexist with individual
    # wheel failures. Never assign the vehicle failure to a passing wheel.
    for item in report["results"]:
        code = DYNAMIC.get(item["code"])
        if item["status"] == "FAIL" and code and not any(r[0] == code for r in rows):
            rows.append((code, []))
    return [
        dict(
            rule=key,
            title=RULES[key].title,
            parts=ids,
            advice=RULES[key].advice,
            options=list(RULES[key].actions),
        )
        for key, ids in rows
    ]
