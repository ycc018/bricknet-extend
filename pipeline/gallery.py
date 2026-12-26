"""Build a portable, read-only index of all tasks in a results directory."""

from html import escape
import json
from pathlib import Path
from urllib.parse import quote

from decision.contract import REQUIRED, require
from generators.builder import NAMES
from .dashboard import _assets, _display, _matched_archive, _record, publish
from .display import _finals
from .files import load, _write

MARK = "<!-- bricknet-gallery-v1 -->"
LABELS = {"PASS": "通过", "UNKNOWN": "待确认", "FAIL": "未通过", "SKIPPED": "跳过"}
COLORS = dict(
    red="红色",
    blue="蓝色",
    yellow="黄色",
    white="白色",
    green="绿色",
    black="黑色",
    orange="橙色",
    grey="灰色",
)


def _link(folder, relative):
    return quote(folder.name, safe="") + "/" + quote(relative)


def _task(folder):
    engine = load(folder)
    summary = engine.result()
    winners = _finals(engine)
    ready = _display(folder, engine, winners)
    versions = []
    for cid, car in engine.pool.candidates.items():
        for version in car["versions"].values():
            if version["active_request_id"]:
                versions.append(
                    _record(folder, version, summary, cid, version["version"] == car["current_version"])
                )
    chosen = {(r["candidate_id"], r["version"]): i for i, r in enumerate(winners)}
    # An incomplete task may have a locally screened candidate. Never give it a delivery badge.
    row = min(
        versions,
        key=lambda r: (
            chosen.get((r["cid"], r["version"]), len(chosen)),
            not r["current"],
            -r["passed"],
            r["cid"],
        ),
        default=None,
    )
    rid = row["request_id"] if row else None
    picture = ready.get(rid, {}).get("image_path")
    if not picture and rid:
        views = _assets(folder, row)
        picture = views[0] if views else None
    initial = next(
        (r for r in versions if row and r["cid"] == row["cid"] and r["version"] == 1 and r["full"]), None
    )
    design = next(
        (r.get("design") for r in summary["generations"] if row and r.get("child_id") == row["cid"]), None
    )
    generator = summary.get("generator", {}).get("name")
    if generator in ("hybrid", "guided"):
        name = "混合生成"
        if design:
            name = COLORS.get(design["color"], "") + NAMES.get(design["kind"], "四轮车")
        method, group = "混合生成 · BrickNet 车身", "hybrid"
        if generator == "guided":
            method, group = "预装部件 · BrickNet 续写", "guided"
    elif generator == "builder" and design:
        name = COLORS.get(design["color"], "") + NAMES.get(design["kind"], "四轮车")
        method, group = "结构化生成", "builder"
    elif generator == "bricknet":
        name, method, group = "BrickNet 自由生成", "神经网络", "bricknet"
    else:
        inputs = summary.get("input_files", [])
        name = inputs[0] if inputs else folder.name
        if name == "n10-12101-0.path":
            name = "卡丁车修复"
        elif name == "blue-tilted.ldr":
            name = "蓝色小车修复"
        method, group = ("文件复验" if not generator else generator), "replay"
        if not generator and row:
            original = engine.pool.current(row["cid"])
            archived = _matched_archive(summary, row, original["ldr"])
            if archived:
                name, method = archived["title"], "归档复验 · " + archived["archive"].split(" · ")[0]
    progress = "未完成复验"
    if row and row["full"]:
        start = (str(initial["passed"]) + " → ") if initial and row["version"] != 1 else ""
        progress = f"{start}{row['passed']}/{len(REQUIRED)}"
    checks = row["checks"] if row else {}
    visual = []
    for key, title in (("body_color", "主色"), ("appearance", "图文匹配")):
        if key in checks:
            code = checks[key]
            desc = (
                "视角分歧"
                if code.get("code") == "APPEARANCE_VIEW_CONFLICT"
                else LABELS.get(code.get("status"), "待确认")
            )
            visual.append(f"{title}{desc}")
    data = dict(
        name=name,
        method=method,
        group=group,
        prompt=summary["prompt"],
        status=summary["status"],
        passed=bool(winners),
        progress=progress,
        visual=" · ".join(visual) or "未评估外观",
        details=row["details"] if row else [],
        checks=len(summary["reports"]),
        count=len(summary["candidates"]),
        url=_link(folder, "index.html"),
        picture=_link(folder, picture) if picture else "",
        high=rid in ready,
        parts=row["parts"] if row else 0,
        version=row["version"] if row else 0,
        display=folder.name,
        tokens=summary["used"]["tokens"],
    )
    return data


def _card(data, lead=False):
    def t(key):
        return escape(str(data[key]))

    pic = (
        f'<img loading="{"eager" if lead else "lazy"}" src="{t("picture")}" alt="{t("name")}">'
        if data["picture"]
        else f'<span class="num">{t("progress")}</span>'
    )
    label = "已交付" if data["passed"] else "未交付" if data["status"] == "STOPPED" else "处理中"
    count = (f"{t('parts')} 件 · " if data["parts"] else "") + f"{t('count')} 个候选 · {t('checks')} 次复验"
    if data["tokens"]:
        count += f" · {t('tokens')} token"
    details = []
    for part in data.get("details", []):
        part_label = escape(part["label"])
        hint = escape(part["note"])
        if part["matched"]:
            if part["key"] == "seat" and part.get("requested"):
                part_label = f'{int(part["requested"])} 个座位'
            details.append(f'<span title="{hint}">已识别{part_label}</span>')
        else:
            details.append(f'<span class="pending" title="{hint}">{part_label}待确认</span>')
    evidence = '<div class="evidence">' + "".join(details) + "</div>" if details else ""
    return f'''<a href="{t("url")}" class="card{" lead" if lead else ""}" data-group="{t("group")}">
    <div class="picture {"studio" if data["high"] else ""}">{pic}</div>
    <div class="body"><div class="meta"><span>{t("method")}</span><span class="{"ok" if data["passed"] else "wait"}">{label}</span></div>
    <h2>{t("name")}</h2><div class="prompt" title="{t("prompt")}">{t("prompt")}</div>
    <div class="result"><b>必检 {t("progress")}</b><span>{t("visual")}</span></div>
    {evidence}
    <div class="detail"><span>{count}</span><span class="go" aria-hidden="true">↗</span></div></div></a>'''


def study_file(root):
    """Accept only an explicit, local comparison that uses this version's static template."""
    f = root / "comparison.html"
    require(f.is_file() and f.resolve() == f and not f.is_symlink(), "请先复制对照实验网页到总览目录的 comparison.html")
    template = Path(__file__).resolve().parents[1] / "experiments" / "visuals.html"
    start, end = template.read_text("utf8").split("__VEHICLE_DATA__")
    html = f.read_text("utf8")
    require(html.startswith(start) and html.endswith(end), "comparison.html 与当前对照页模板不匹配")
    payload = html[len(start):-len(end)]
    data = json.loads(payload)
    require(
        "<" not in payload and isinstance(data, dict)
        and isinstance(data.get("pairs"), list) and len(data["pairs"]) == 40
        and isinstance(data.get("manifests"), dict) and {"bricknet", "hybrid"} <= set(data["manifests"])
        and set(data["manifests"]) <= {"bricknet", "hybrid", "guided"}
        and isinstance(data.get("images"), dict) and isinstance(data.get("files"), dict),
        "对照实验数据无效",
    )
    return f


def build(root, *, include_study=False):
    """All direct child tasks, including failures. Never write into an arbitrary HTML page."""
    root = Path(root).resolve()
    require(root.is_dir() and not (root / "state.json").exists(), "请选择包含多个任务的上级目录")
    if include_study:
        study_file(root)
    page = root / "index.html"
    require(
        not page.is_symlink() and (not page.exists() or page.read_text(encoding="utf8").startswith(MARK)),
        "已有其他 index.html，请在单独的结果目录中创建总览",
    )
    tasks = []
    for path in sorted(root.iterdir()):
        if not (path / "state.json").is_file():
            continue
        require(
            path.resolve() == path and (path / "state.json").resolve().is_relative_to(path),
            "请勿在演示目录使用外部任务链接",
        )
        child = path / "index.html"
        require(
            not child.is_symlink()
            and (
                not child.exists()
                or '<script id="result" type="application/json">' in child.read_text(encoding="utf8")
            ),
            "任务目录含其他同名页面",
        )
        tasks.append((_task(path), path))
    require(tasks, "找不到已保存的任务，请选择含任务子目录的文件夹")
    for _, path in tasks:
        publish(path)
    groups = {"bricknet": "自由生成", "hybrid": "混合生成", "guided": "预装部件", "builder": "结构化生成", "replay": "文件复验"}
    tasks.sort(key=lambda entry: (tuple(groups).index(entry[0]["group"]), entry[1].name))
    cards = "\n".join(_card(row, i == 0 and len(tasks) % 3 == 1) for i, (row, _) in enumerate(tasks))
    counts = {key: sum(row["group"] == key for row, _ in tasks) for key in groups}
    filters = "".join(
        f'<button type="button" aria-pressed="false" data-choose="{k}">{v} <small>{counts[k]}</small></button>'
        for k, v in groups.items()
        if counts[k]
    )
    template = Path(__file__).with_name("gallery.html").read_text(encoding="utf8")
    html = (
        template.replace("__COUNT__", str(len(tasks)))
        .replace("__STUDY__", '<a class="study" href="comparison.html">生成对照实验 →</a>' if include_study else "<small>离线结果集</small>")
        .replace("__FILTERS__", filters)
        .replace("__CARDS__", cards)
    )
    _write(page, MARK + "\n" + html)
    return page
