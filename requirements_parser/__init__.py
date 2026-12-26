"""Small, conservative mapping from vehicle descriptions to optional visual checks."""

import re

PALETTE = {"red": 4, "blue": 1, "green": 2, "yellow": 14, "white": 15, "black": 0, "grey": 7, "orange": 25}

COLORS = {
    "红": "red",
    "黄": "yellow",
    "蓝": "blue",
    "绿": "green",
    "黑": "black",
    "白": "white",
    "灰": "grey",
    "橙": "orange",
}
EN = "|".join(COLORS.values())
ZH = "".join(COLORS)


def body_color(prompt):
    """Pick a single unambiguous vehicle colour. Never use a wheel colour by default."""
    text = prompt.lower().replace("gray", "grey").replace("–", "-")
    if re.search(r"\b(?:not|without|except|non|no)\b|不要|非|不是|除了", text):
        return None
    # Accessories may have their own colours (notably two-tone police lights).
    text = re.sub(
        rf"\b(?:{EN})\s*(?:and|/|&|-)\s*(?:{EN})\s+(?:light bars?|lights?|wheels?|tires?|tyres?)\b",
        "accessory",
        text,
    )
    text = re.sub(rf"[{ZH}]色?[和、与/]?[{ZH}]色?(?:警灯|灯带|车灯|轮胎|车轮)", "配件", text)
    if re.search(rf"\b(?:{EN})\s*(?:and|or|/|&|-)\s*(?:{EN})\b|[{ZH}]色?[和或、/与]?[{ZH}]", text):
        return None
    names = set(
        re.findall(
            rf"\b({EN})\s+(?:(?:lego|toy|race|racing|sports?|police|small|compact|pickup|brick|model|off[- ]road|four[- ]wheeled|(?:single|one|two|four|[124])[- ]seat(?:er)?)\s+)*"
            r"(?:car|sedan|truck|pickup|kart|go[- ]?kart|van|bus|vehicle|chassis|body|frame)\b",
            text,
        )
    )
    names.update(re.findall(rf"\b(?:body|frame|vehicle|car)\s+(?:is |in )?({EN})\b", text))
    for found in re.findall(
        rf"[{ZH}]色?(?=的?(?:乐高)?(?:积木)?(?:小型)?(?:四轮)?(?:[单双一两二12]座)?(?:小车|小?(?:汽车|货车|卡丁车|赛车|卡车|跑车|轿车|警车|皮卡)|车身|车(?!轮|灯|胎|窗|座|顶|门|架|轴|牌|头|尾|标)))",
        text,
    ):
        names.add(COLORS[found[0]])
    names.update(COLORS[x] for x in re.findall(rf"车身(?:颜色|主色)?(?:是|为|用|采用)?([{ZH}])色", text))
    return next(iter(names)) if len(names) == 1 else None


def normalize_color(name):
    label = name.strip().lower().replace("gray", "grey")
    return COLORS.get(label.removesuffix("色"), label)


def preferences(prompt, *, color=None, min_score=None, no_visual=False):
    if no_visual:
        if color is not None or min_score is not None:
            raise ValueError("--no-visual 不能与颜色或图文阈值一起使用")
        return {}
    if min_score is not None and not prompt:
        raise ValueError("--min-score 需要提供车辆描述")
    if color is not None and not color.strip():
        raise ValueError("车身颜色不能为空")
    preferred = {}
    if prompt:
        preferred["appearance"] = {"min_score": 0.5 if min_score is None else min_score}
    target = normalize_color(color) if color else body_color(prompt or "")
    if target:
        preferred["body_color"] = {"value": target}
    return preferred
