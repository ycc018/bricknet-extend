"""阶段四。可见车身主色与整车图文匹配分别出具证据。"""

from collections import Counter
from functools import lru_cache

from bricknet import load_catalog
from bricknet.collision import data_dir

from .topology import BELT_TYRE
from .views import RGB, render


MODEL = "siglip2-base-patch16-224"
COLORS = {"红色": "red", "黄色": "yellow", "蓝色": "blue", "绿色": "green",
          "黑色": "black", "白色": "white", "灰色": "grey", "橙色": "orange"}


def body_color(value, views, excluded, vehicle, cfg):
    catalog = load_catalog()
    expected = value.strip().lower().replace("gray", "grey")
    expected = COLORS.get(expected, expected)
    minimum = cfg["min_body_visibility"]
    majority = cfg["min_body_color_share"]
    summary = dict(expected=expected, excluded_part_ids=sorted(excluded),
                   min_body_visibility=minimum, min_body_color_share=majority)
    evidence = [summary]
    winners, totals = [], Counter()
    contributors = {}
    usable = 0
    for detail, surfaces in views:
        counts, ids = Counter(), set()
        for i, code, pixels in surfaces:
            if i in excluded:
                continue
            ids.add(i)
            color = catalog.code_to_color.get(code, "unknown")
            # 透明件及未解析的当前色只计入分母，不能为任一实色投票。
            if code in (16, 24) or "trans " in color:
                color = "unknown"
            elif expected in COLORS.values() and color.split()[-1] in COLORS.values():
                color = color.split()[-1]
            counts[color] += pixels
        pixels = counts.total()
        record = dict(detail, body_part_ids=sorted(ids), body_pixels=pixels, color_pixels=dict(counts))
        evidence.append(record)
        if not pixels or pixels < minimum * detail["visible_pixels"]:
            continue
        usable += 1
        totals.update(counts)
        for i, code, _ in surfaces:
            if i not in excluded:
                contributors.setdefault(code, set()).add(i)
        color, count = counts.most_common(1)[0]
        if color != "unknown" and count > pixels * majority:
            winners.append(color)
            record["dominant_color"] = color
    summary.update(usable_views=usable, color_pixels=dict(totals))
    summary["materials"] = [dict(color_code=code, part_ids=sorted(ids)) for code, ids in sorted(contributors.items())]
    if totals:
        summary["expected_share"] = totals[expected] / totals.total()
    if not vehicle:
        status, code, reason = "UNKNOWN", "NO_VEHICLE_REFERENCE", "未识别车轮或车辆结构，无法划定车身。"
    elif expected not in catalog.color_to_code or catalog.color_to_code[expected] in (16, 24) or "trans " in expected:
        status, code, reason = "UNKNOWN", "UNKNOWN_COLOR", "目标色无法对应到已知的 LDraw 实色。"
    elif usable < 2:
        status, code, reason = "UNKNOWN", "BODY_NOT_VISIBLE", "车身在至少两个视角中需要有足够的可见面积。"
    elif len(set(winners)) > 1:
        status, code, reason = "UNKNOWN", "COLOR_VIEW_CONFLICT", "不同视角的主色不一致。"
    elif len(winners) < 2 or totals[winners[0]] <= majority * totals.total():
        status, code, reason = "UNKNOWN", "COLOR_UNCERTAIN", "混色、透明件或未知材质使主色证据不足。"
    else:
        observed = winners[0]
        summary.update(observed=observed, observed_share=totals[observed] / totals.total())
        if observed == expected:
            status, code, reason = "PASS", "OK", f"可见车身主色为 {observed}。"
        else:
            status, code, reason = "FAIL", "BODY_COLOR_MISMATCH", f"要求 {expected}，可见车身主色为 {observed}。"
    return dict(status=status, code=code, reason=reason, evidence=evidence)


@lru_cache(maxsize=1)
def load_siglip(path):
    import torch
    from transformers import AutoTokenizer, SiglipImageProcessor, SiglipModel, SiglipProcessor

    processor = SiglipProcessor(SiglipImageProcessor.from_pretrained(path, local_files_only=True),
                                AutoTokenizer.from_pretrained(path, local_files_only=True))
    model = SiglipModel.from_pretrained(path, local_files_only=True, use_safetensors=True)
    return processor, model.to("cuda" if torch.cuda.is_available() else "cpu").eval()


def siglip_scores(path, text, images):
    import torch

    processor, model = load_siglip(path)
    inputs = processor(text=[text], images=images, padding="max_length", max_length=64, return_tensors="pt")
    if inputs.input_ids.shape[1] > 64:
        return []
    with torch.inference_mode():
        return model(**inputs.to(model.device)).logits_per_image[:, 0].sigmoid().tolist()


def appearance(params, images, views):
    text = params.get("description", "").strip()
    summary = dict(model=MODEL, description=text)
    evidence = [summary, *(d.copy() for d, _ in views)]
    path = data_dir() / "models" / MODEL
    unknown = sorted({code for _, surfaces in views for _, code, _ in surfaces if code not in RGB})
    if not text:
        return dict(status="UNKNOWN", code="NO_DESCRIPTION", reason="缺少外观描述。", evidence=evidence)
    if any(not d["visible_pixels"] for d, _ in views):
        return dict(status="UNKNOWN", code="EMPTY_VIEW", reason="存在不可见的视角，无法比较整车外观。", evidence=evidence)
    if unknown:
        summary["unknown_color_codes"] = unknown
        return dict(status="UNKNOWN", code="UNKNOWN_MATERIAL", reason="预览图中存在未映射的材质。", evidence=evidence)
    if not (path / "model.safetensors").is_file():
        return dict(status="UNKNOWN", code="MISSING_VISUAL_MODEL", reason="缺少本地图文模型权重。", evidence=evidence)

    try:
        scores = siglip_scores(path, text, images)
    except ImportError:
        return dict(status="UNKNOWN", code="MISSING_VISUAL_DEPENDENCY",
                    reason="未能加载图文评分依赖，请检查 PyTorch 和 Transformers。", evidence=evidence)
    if not scores:
        return dict(status="UNKNOWN", code="DESCRIPTION_TOO_LONG", reason="外观描述超过 64 个词元。", evidence=evidence)
    for row, score in zip(evidence[1:], scores, strict=True):
        row["score"] = score
    summary.update(score=sum(scores) / len(scores), max_score=max(scores), min_view_score=min(scores))
    # 相似度没有经实物或人工标签标定。未设验收线时仅为偏好提供比较依据。
    if "min_score" not in params:
        status, code, reason = "UNKNOWN", "SCORE_ONLY", "已记录图文匹配分，未指定通过阈值。"
    else:
        threshold = summary["min_score"] = params["min_score"]
        if min(scores) >= threshold:
            status, code, reason = "PASS", "OK", "各视角的图文匹配分均达到指定阈值。"
        elif max(scores) < threshold:
            status, code, reason = "FAIL", "APPEARANCE_MISMATCH", "各视角的图文匹配分均低于指定阈值。"
        else:
            status, code, reason = "UNKNOWN", "APPEARANCE_VIEW_CONFLICT", "不同视角的图文匹配分跨越指定阈值。"
    return dict(status=status, code=code, reason=reason, evidence=evidence)


def visual_checks(g, report, scope, views_dir):
    models = report["parts"]
    missing = [i for i, stem in enumerate(models) if not (data_dir() / "glb" / f"{stem}.glb").is_file()]
    if missing:
        return {key: dict(status="UNKNOWN", code="MISSING_VISUAL_MESH", reason="缺少外观网格，无法确认遮挡关系。",
                          evidence=[dict(part_ids=missing, models=[models[i] for i in missing])]) for key in scope}
    try:
        images, views = render(g, models, views_dir)
    except ImportError:
        return {key: dict(status="UNKNOWN", code="MISSING_VISUAL_DEPENDENCY",
                          reason="未能加载渲染依赖，请检查 Pillow 和 trimesh。", evidence=[]) for key in scope}
    wheels = report["checks"].get("wheel_count", {})
    wheel_ids = set(wheels.get("detected", [])) | set(wheels.get("unresolved", []))
    catalog = load_catalog()
    names = [catalog.id_to_name[pid] for pid in g.part_ids]
    tyres = {i for i, name in enumerate(names) if name.startswith("tyre ") or name == BELT_TYRE}
    for detail, _ in views:
        detail["wheel_part_ids"] = sorted((wheel_ids | tyres).intersection(detail["part_ids"]))
    results = {}
    if "body_color" in scope:
        shafts = {i for joint in report["joints"] for i in joint.get("shafts", [])}
        shafts.update(i for i, name in enumerate(names) if name.startswith(("technic axle ", "wheel cover ")))
        vehicle = bool(wheel_ids) or any(n.startswith("car ") or "wheel pin" in n or "wheels holder" in n for n in names)
        results["body_color"] = body_color(scope["body_color"]["value"], views, wheel_ids | tyres | shafts,
                                           vehicle, report["config"])
    if "appearance" in scope:
        results["appearance"] = appearance(scope["appearance"], images, views)
    return results
