"""Chinese lab log. All values come from this run."""

from collections import Counter
from html import escape
from decision.catalog import ACTIONS

from decision.contract import FULL_SCOPES, REQUIRED

CHECKS = {
    "parse": "装配解析",
    "connectivity": "连通",
    "duplicate": "重复放置",
    "static_collision": "静态碰撞",
    "wheel_count": "四个轮位",
    "alignment": "同轴",
    "mount": "安装配合",
    "rotation": "旋转自由度",
    "retention": "轴向限位",
    "sweep": "整圈净空",
    "stability": "重力稳定性",
    "ground_contact": "四轮接地",
    "straight_roll": "平地直行",
    "body_color": "车身主色",
    "appearance": "外观",
}
ROUTES = {
    "REPLACE_TYRE": "换胎",
    "MOVE_SUPPORT": "移动轮组支座",
    "MOVE_GUARD": "移动挡泥板",
    "REMOVE_GUARD": "移除获准的挡泥板",
    "MOVE_OBSTACLE": "移动障碍件",
    "EXPAND": "扩大搜索",
}
STATES = {"ELIGIBLE": "合格", "FAILED": "失败", "INCOMPLETE": "证据不足", None: "待检"}
REASONS = {
    "BATCH_VERIFIED": "本批已验完，等待决策",
    "INITIAL_SAMPLED": "已保存首批采样进度，等待完成本批生成和验证",
    "FULL_REPORT": "等待综合报告",
    "TARGET_REACHED": "已达到目标",
    "CHECK_BUDGET": "检查次数已用完",
    "TOKEN_BUDGET": "剩余额度不够下一次生成",
    "TIME_BUDGET": "执行时间已用完",
    "TRIAL_BUDGET": "已达到试装上限",
    "GENERATOR_UNAVAILABLE": "生成器不可用",
    "EVIDENCE_INCOMPLETE": "缺少新的验证依据",
    "NO_FEASIBLE_ACTION": "没有可继续执行的动作",
    "NO_VALID_CANDIDATE": "没有可送验的完整装配",
}


def _list(items):
    return "、".join(CHECKS.get(k, str(k)) for k in items) or "—"


def next_step(result, *, refittable=()):
    """Explain a stopped task using current evidence. This does not rank or admit vehicles."""
    if result.get("status") != "STOPPED" or result.get("accepted") or result.get("generator_error"):
        return None

    def hint(summary, action, candidate=None):
        return dict(summary=summary, action=action, candidate=candidate)

    if result.get("requests"):
        return hint("有尚未返回的综合报告。", "先检查未完成的请求和剩余验证预算，避免重复生成。")
    if not result.get("candidates"):
        errors = Counter(item.get("error") for item in result.get("generations", []) if item.get("error"))
        names = {"NO_EOS": "未生成完整序列", "INSUFFICIENT_BODY": "车身件不足", "INVALID_SEQUENCE": "装配序列无法解析"}
        counts = "、".join(f"{names.get(k, '其他生成错误')} {n} 次" for k, n in errors.items())
        if not counts:
            return None
        return hint(f"没有可送验的装配。{counts}。", "可简化描述或换种子再试。只需要演示时，可以选「结构化生成」。")

    rows = [r for r in result["candidates"] if r.get("scope") in FULL_SCOPES and not r.get("awaiting")
            and (r.get("failed") or r.get("pending"))]
    if not rows:
        return None
    # Prefer a candidate with a checked refit path, then the fewest unresolved required checks.
    car = min(rows, key=lambda r: (r["candidate_id"] not in refittable, len(r["failed"]) + len(r["pending"]),
                                   len(r["failed"]), r["candidate_id"]))
    cid = car["candidate_id"]
    label = f"{cid} v{car['version']}"
    if cid in refittable:
        return hint(f"{label} 只缺车轮防脱证据，尚未合格。",
                    "在启动窗口点「改装已有任务…」，选择原任务目录。程序会尝试换装双轴并单独复验，保留原车。", cid)
    problems = []
    if car["failed"]:
        problems.append(_list(car["failed"]) + "未通过")
    if car["pending"]:
        problems.append(_list(car["pending"]) + "缺少证据")
    action = "查看右侧必检结果，逐项核对原因和报告。"
    if "static_collision" in car["failed"]:
        action = "切到「三维模型」，用「零件定位」查看发生穿插的零件。缺少展示网格时请查看验证报告。"
    elif "wheel_count" in car["failed"]:
        action = "先核对轮毂和轮胎是否配对。重新生成时可选「混合生成」，固定四轮底盘。"
    elif "retention" in car["pending"]:
        action = "请查看轴向限位的验证依据。仅凭推行仿真无法确认实际防脱能力。"
    return hint(label + "　" + "，".join(problems) + "。", action, cid)


def _number(x):
    return "—" if x is None else f"{x:.3f}"


def _plain(value):
    return (
        escape(" ".join(str(value).split()))
        .replace("|", "&#124;")
        .replace("[", "&#91;")
        .replace("]", "&#93;")
    )


def _steps(items):
    return "、".join(f"#{k}" for k in items) or "—"


def selected_cost(plan):
    """Only the chosen rollback has an estimate. A missing estimate is not zero."""
    return next(
        (item["cost"] for item in plan.get("estimates", []) if item["keep"] == plan.get("keep")),
        None,
    )


def _estimates(lines, row):
    plan = row["plan"]
    if not plan.get("estimates"):
        return
    names = {"tyre": "轮胎", "rim": "轮毂", "mount": "轮架", "guard": "挡泥板",
             "base": "底板", "body": "车身"}
    lines.extend([
        f"### 回滚选点 · 种子 {row['seed']}", "",
        "按相同故障组合和续写起点统计其他车辆的阶段一修复记录。"
        "成本按本车剩余序列估算，实际用量见生成记录。", "",
        "| 保留件数 | 从哪里开始重写 | 参考车辆 | 命中 / 尝试 | P | 预计 token | 每千 token 收益 |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for item in plan["estimates"]:
        rate = item["probability"]
        pct = f"{rate:.1%}" if rate is not None else "样本不足"
        mark = " ✓" if item["keep"] == plan["keep"] else ""
        lines.append(
            f"| {item['keep']}{mark} | {names.get(item['scope'], '未分类')} | {item['cars']} | "
            f"{item['hits']}/{item['attempts']} | {pct} | {item['cost']} | {_number(item['per_1000'])} |"
        )
    lines.append("")


def _search(lines, search):
    cid, v = search["candidate_id"], search["parent_version"]
    lines.extend(
        [
            f"## {cid} 的试装比较",
            "",
            f"[查看原车]({cid}/v{v}/model.ldr) · [查看原始报告]({cid}/v{v}/stage-one.json)",
            "",
        ]
    )
    if search.get("source_request"):
        lines.extend(
            [
                (
                    f"本次定位来自[综合报告](reports/{search['source_request']}.json)。"
                    "局部试装用于筛选，整车结论见各版本的综合复验记录。"
                ),
                "",
            ]
        )
    for f in search["findings"]:
        depth = f"穿入 {f['depth_ldu']:.3f} LDU，" if "depth_ldu" in f else ""
        lines.append(
            f"- {f['category']}　{_steps(f.get('parts', []))}　{depth}合并 {len(f['sources'])} 条证据。"
        )
    if not search["routes"]:
        lines.extend(["", "本轮没有可执行的局部试装路线。", ""])
        return
    lines += [
        "",
        "| 路线 | 非原样组合 | 实际试装 | 依冲突排除 | 过初筛 | 搜索完成 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for name, r in search["routes"].items():
        lines.append(
            f"| {ROUTES[name]} | {r['space']} | {r['tried']} | {r['pruned']} | "
            f"{r['screened']} | {'是' if r['done'] else '否'} |"
        )
    lines.append("")
    expand = search["routes"].get("EXPAND", {})
    if expand.get("blocked") == "EDIT_LIMIT":
        lines += [f"至少需改 {expand['lower_bound']} 处才能覆盖现有冲突，超过本轮两处上限。", ""]
    if expand.get("blocked") == "INVARIANT_CONFLICT":
        lines += ["存在无法由已允许动作改变的冲突对。", ""]
    if search["stop_reason"] == "EXPANDED_WITNESS":
        lines.extend(["扩大搜索已找到首个可送验方案，未穷举全部组合。", ""])
    elif not search["complete"]:
        lines.extend([f"搜索未完成（{search['stop_reason']}）。下面只比较已复验的方案。", ""])
    if not search["picks"]:
        lines.extend(["本轮没有方案通过初筛。", ""])
        return
    lines.extend(
        [
            "| 选择依据 | 版本 | 改动的原车零件 | 最小同侧胎间隙 | 最大静态穿入 | 旋转最大穿入 | 减少的支座连接 |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    labels = {"preferred": "优先送验", "original_tyres": "保留原胎", "minimal_change": "少改零件"}
    for kind, trial in search["picks"].items():
        s = next(x for x in search["solutions"] if x["trial"] == trial)
        v = s.get("version")
        link = f"[v{v} · {ROUTES[s['route']]}]({cid}/v{v}/model.ldr)" if v else "已有相同装配"
        lines.append(
            f"| {labels[kind]} | {link} | {_steps(s['touched'])} | "
            f"{_number(s['min_gap_ldu'])} | {_number(s['max_depth_ldu'])} | "
            f"{_number(s['peak_rotation_ldu'])} | {s['stud_loss']} |"
        )
    lines += [
        "",
        "表中长度单位为 LDU。胎间隙用轮胎外包络估算，负值提示余量不足。碰撞结论来自网格复验。",
        "在通过初筛的方案中，先比较待确认项和转动记录，再看同支座配胎、正间隙、支座连接及改动量。",
        "表中各版本都是本地候选，当前送验的版本与结果见上方判定。",
        "",
    ]


def _edits(lines, result):
    if not result.get("edits"):
        return
    lines.extend(["## 逐版修改", ""])
    reverted = {(e["candidate_id"], e["rejected_version"]) for e in result.get("events", [])
                if e["action"] == "REVERT_EDIT"}
    for edit in result["edits"]:
        cid, v = edit["candidate_id"], edit["version"]
        label = ACTIONS.get(edit["action"], edit["action"])
        note = "（已退回上版）" if (cid, v) in reverted else ""
        lines.append(f"- {cid} v{edit['parent_version']} → [v{v}]({cid}/v{v}/model.ldr)　"
                     f"{_plain(label)}{note}　[原报告](reports/{edit['source_request']}.json)")
    lines.append("")


def _external_reports(lines, result, views):
    reports = [e for e in result["events"] if e["action"] == "REPORT"]
    if not reports:
        return
    current = {r["request_id"]: r for r in result["candidates"] if r["scope"] in ("v0.1", "v0.2")}
    labels = {"PASS": "通过", "FAIL": "未通过", "UNKNOWN": "待确认", "SKIPPED": "跳过"}
    lines.extend(["## 综合复验记录", ""])
    for event in reports:
        rid = event["request_id"]
        row = current.get(rid)
        tag = "当前" if row else "历史"
        checks_data = result.get("reports", {}).get(rid, {})
        passed = sum(k in REQUIRED and v["status"] == "PASS" for k, v in checks_data.items())
        count = f" · 必检通过 {passed}/13" if checks_data else ""
        lines.append(
            f"- {tag} · [{event['candidate_id']} v{event['version']}](reports/{rid}.json)"
            f" · {STATES[event['outcome']]}{count}"
        )
        if views.get(rid):
            lines.append(
                "  - 查看渲染　" + " · ".join(f"[视角 {i}]({name})" for i, name in enumerate(views[rid], 1))
            )
        seen = set()
        for entry in result.get("diagnoses", {}).get(rid, []):
            if entry["rule"] in seen:
                continue
            seen.add(entry["rule"])
            lines.append(f"  - {entry['rule']} · {entry['title']}。{entry['advice']}。")
        for key, detail in checks_data.items():
            if key in REQUIRED and detail["status"] in ("FAIL", "UNKNOWN"):
                lines.append(
                    f"  - {CHECKS[key]}{labels[detail['status']]}　{_plain(detail['reason'])} "
                    f"({_plain(detail['code'])})"
                )
        for f in event["findings"]:
            checks = _list(dict.fromkeys(s["check"] for s in f["sources"]))
            parts = _steps(f["parts"]) or "未提供实例编号"
            lines.append(f"  - {f['category']}　{checks}　{parts}")
        if row and row["next_check"]:
            lines.append(f"  - 优先补充{CHECKS[row['next_check']]}的证据。同一版本补检仍须返回完整报告。")
        if row and row["preferences"]:
            names = dict(CHECKS)
            if result.get("preferences") is None:
                names["body_color"] = "红色车身"
            lines.append(
                "  - 外观偏好　" + "、".join(names[k] + labels[v] for k, v in row["preferences"].items())
            )
        for key in ("body_color", "appearance"):
            if key in checks_data:
                detail = checks_data[key]
                score = f"（四视图均分 {detail['score']:.3f}）" if "score" in detail else ""
                lines.append(f"  - {CHECKS[key]}　{_plain(detail['reason'])}{score}")
        details = result.get("requested_details", {}).get(row["candidate_id"], []) if row else []
        if details:
            lines.append("  - 需求细节仅按已知零件与组合核对，不影响机械判定。")
            for detail in details:
                state = "有证据" if detail["matched"] else "待确认"
                lines.append(f"    - {detail['label']} · {state}　{detail['note']}")
    lines.append("")


def _review_section(lines, result, views):
    rows = result.get("review_candidates", [])
    if not rows:
        return
    lines += [
        "## 待实物验证 · 12/13 项通过",
        "",
        "仅车轮卡扣的轴向防脱力待实测。静置和直行仿真假设车轮不会脱落。以下候选不计入正式合格数。",
        "",
    ]
    if (
        result["status"] == "STOPPED"
        and not result["accepted"]
        and not result["requests"]
        and not any(result["limits"].get(k) for k in ("protected", "removable", "keep_tyres", "min_studs"))
    ):
        lines += [
            "可在启动窗口点「改装已有任务…」，选择本目录。匹配的轮组会换成双轴，在新任务中按原描述复验。",
            "",
        ]
    item = result.get("review_preview")
    if item:
        title = f"{item['candidate_id']} v{item['version']}"
        if item["status"] == "READY":
            lines.append(f"**{title} 待实物验证**　[打开标准预览]({item['image_path']})")
            if item.get("scene_path"):
                lines[-1] += f" · [Blender 场景]({item['scene_path']})"
            lines += ["", f"![{title} 待实物验证]({item['image_path']})", ""]
        else:
            lines += [f"{title} 预览失败　{_plain(item.get('error', '请重试'))}", ""]
    lines.extend(["| 候选 | 图文匹配 | 均分 | 核对依据 |", "| --- | --- | ---: | --- |"])
    labels = {"PASS": "通过", "FAIL": "未通过", "UNKNOWN": "待确认", "SKIPPED": "跳过"}
    for row in rows:
        rid = row["request_id"]
        name = f"{row['candidate_id']} v{row['version']}"
        label = labels.get(row["preferences"].get("appearance"), "未请求")
        source = f"[综合报告](reports/{rid}.json)"
        if views.get(rid):
            source += f" · [验证视图]({views[rid][0]})"
        lines.append(
            f"| [{name}]({row['model_path']}) | {label} | {_number(row['appearance_score'])} | {source} |"
        )
    lines.append("")


def selection_counts(result):
    passed = sum(row["outcome"] == "ELIGIBLE" for row in result["candidates"])
    return f"通过必检 {passed} 辆，入选 {len(result['accepted'])} 辆，目标 {result['limits']['target']} 辆"


def markdown(result, *, views=None):
    used = result["used"]
    caption = (result.get("preferences") or {}).get("appearance", {}).get("description")
    source = []
    if result.get("axle_refits"):
        source.append("双轴改装 · 按原描述独立复验")
    if result.get("input_files"):
        source.append("文件复验　" + "、".join(map(_plain, result["input_files"])))
    if result.get("generator"):
        name = result["generator"]["name"]
        source.append({"bricknet": "BrickNet 自由生成", "builder": "结构化生成 · 本地装配规则",
                       "hybrid": "混合生成 · 双轴底盘与 BrickNet 车身",
                       "guided": "预装部件 · 车型部件与 BrickNet 续写"}.get(
            name, "生成器　" + _plain(name)))
    lines = [
        "# 四轮小车决策记录",
        "",
        *(["来源　" + " · ".join(source), ""] if source else []),
        f"任务描述　{_plain(result['prompt'])}",
        "",
        *([f"图文评分用语　{_plain(caption)}", ""] if caption and caption != result["prompt"] else []),
        f"**{REASONS[result['reason']]}**　{selection_counts(result)}。",
        "",
        "只有同一版本、同一次综合报告中的 13 个必检项全部通过，才可交付。阶段一不覆盖重力稳定性、四轮接地和平地直行。",
        "外观偏好在各组内排序，不改变必检结论。",
        "",
    ]
    for row in result.get("axle_refits", []):
        lines.append(
            f"- 原车 {row['source_candidate']} v{row['source_version']} → {row['candidate_id']}　"
            f"保留 {row['preserved']} 件，替换 {len(row['holders'])} 个轮架或底板，拆除 4 对轮毂和轮胎，"
            f"增加 {row['added']} 件，垫高 {row['spacer_ldu']} LDU。原请求 {_plain(row['source_request'])}。"
        )
    for x in result["accepted"]:
        path = f"accepted/{x['candidate_id']}-v{x['version']}.ldr"
        lines.append(f"- [打开合格模型]({path}) · [综合报告](reports/{x['request_id']}.json)")
    for item in result.get("display", []):
        title = f"{item['candidate_id']} v{item['version']}"
        if item["status"] == "READY":
            lines.append(f"- {title} · [高清图]({item['image_path']}) · {item['width']} × {item['height']}")
            if item.get("scene_path"):
                lines[-1] += f" · [Blender 场景]({item['scene_path']})"
            view_paths = item.get("view_paths")
            if view_paths:
                labels = {"front": "前视", "rear": "后视", "left": "左视", "right": "右视", "top": "俯视"}
                lines.append(
                    "  - " + " · ".join(f"[{label}]({view_paths[k]})" for k, label in labels.items())
                )
        else:
            label = {"PENDING": "待渲染", "RUNNING": "渲染中", "FAILED": "渲染失败"}[item["status"]]
            note = item.get("error") or item.get("reason", "")
            lines.append(f"- {title} · 高清图{label}　{_plain(note)}")
    if result.get("display"):
        lines.append("- [查看渲染记录](display.json)")
    _review_section(lines, result, views or {})
    lines.extend(
        [
            "",
            "## 当前候选",
            "",
            "| 车与版本 | 依据 | 结论 | 明确失败 | 等待证据 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for r in result["candidates"]:
        link = f"[{r['candidate_id']} · v{r['version']}]({r['model_path']})"
        evidence = {"v0.1": "综合报告", "v0.2": "综合报告", "stage_one": "阶段一", None: "尚未验证"}[
            r["scope"]
        ]
        lines.append(
            f"| {link} | {evidence} | {STATES[r['outcome']]} | {_list(r['failed'])} | {_list(r['pending'])} |"
        )
    lines.append("")
    _edits(lines, result)
    _external_reports(lines, result, views or {})
    if result["requests"]:
        lines += [
            "## 待验证请求",
            "",
            (
                "验证器 v0.1 直接读取请求文件，模型路径相对请求文件。"
                if result["requests"][0]["schema_version"] == "0.1"
                else "模型路径以本目录为起点。请让验证器返回完整 v0.2 报告，保留请求号、候选号和版本。"
            ),
            "",
        ]
        for q in result["requests"]:
            lines.append(f"- [{q['candidate_id']} · v{q['version']}](requests/{q['request_id']}.json)")
        lines.append("")
    for page in result.get("comparisons", []):
        lines.extend([f"[打开三维对照 · {page[8:-5]}]({page})", ""])
    for search in result["searches"]:
        _search(lines, search)
    if result["generations"]:
        lines.extend(
            [
                "## 生成记录",
                "",
                f"起始随机种子　{result['limits']['seed']}。复跑时请使用相同描述、模型和参数。",
                "",
                "| 动作 | 种子 | 保留件数 | 预计 token | 实际 token | 结果 |",
                "| --- | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for row in result["generations"]:
            action = {"GENERATE": "首批生成", "ROLLBACK": "回滚", "RESAMPLE": "补采样"}[row["action"]]
            if row.get("visual_retry"):
                action = "外观补采样"
            cid, version = row.get("child_id"), row.get("version")
            status = (
                _plain(row["error"])
                if row.get("error")
                else f"[{cid} v{version}]({cid}/v{version}/model.ldr)"
            )
            design = row.get("design", {})
            if "fixed" in design:
                status += f" · 预装 {design['fixed']} 件"
            if "attached" in design:
                status += f" · 车身采用 {design['attached']}/{design['proposed']} 件"
            lines.append(
                f"| {action} | {row['seed']} | {row['plan'].get('keep', 0)} | "
                f"{selected_cost(row['plan']) or '—'} | {row.get('tokens', '—')} | {status} |"
            )
        lines.append("")
        for row in result["generations"]:
            _estimates(lines, row)
    lines.extend(
        [
            "## 本次用量",
            "",
            (
                f"首批生成 {used.get('initial', 0)} 次，检查 {used['checks']} 次，试装 {used['trials']} 次，回滚 {used['rollbacks']} 次，"
                f"补采样 {used['resamples']} 次，消耗 {used['tokens']} 个生成 token。"
            ),
            f"未导入的记录有 {len(result['invalid'])} 条。",
            "",
            "[查看逐次动作和复验数据](decision.json) · [查看候选与版本](pool.json)",
            "",
        ]
    )
    return "\n".join(lines)
