"""Chinese lab log. All values come from this run."""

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
    "body_color": "红色车身",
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
    "FULL_REPORT": "等待综合报告",
    "TARGET_REACHED": "已达到目标",
    "CHECK_BUDGET": "检查次数已用完",
    "TOKEN_BUDGET": "剩余额度不够下一次生成",
    "TIME_BUDGET": "执行时间已用完",
    "TRIAL_BUDGET": "已达到试装上限",
    "GENERATOR_UNAVAILABLE": "生成器不可用",
    "EVIDENCE_INCOMPLETE": "缺少新的验证依据",
    "NO_FEASIBLE_ACTION": "没有可继续执行的动作",
}


def _list(items):
    return "、".join(CHECKS.get(k, str(k)) for k in items) or "—"


def _number(x):
    return "—" if x is None else f"{x:.3f}"


def _steps(items):
    return "、".join(f"#{k}" for k in items) or "—"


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
                    "局部复验范围限于阶段一，修复是否有效仍要送原检查方确认。"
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


def _external_reports(lines, result):
    reports = [e for e in result["events"] if e["action"] == "REPORT"]
    if not reports:
        return
    current = {r["request_id"]: r for r in result["candidates"] if r["scope"] == "v0.2"}
    labels = {"PASS": "通过", "FAIL": "未通过", "UNKNOWN": "待确认", "SKIPPED": "跳过"}
    lines.extend(["## 综合复验记录", ""])
    for event in reports:
        rid = event["request_id"]
        row = current.get(rid)
        tag = "当前" if row else "历史"
        lines.append(
            f"- {tag} · [{event['candidate_id']} v{event['version']}](reports/{rid}.json)"
            f" · {STATES[event['outcome']]}"
        )
        for f in event["findings"]:
            checks = _list(dict.fromkeys(s["check"] for s in f["sources"]))
            parts = _steps(f["parts"]) or "未提供实例编号"
            lines.append(f"  - {f['category']}　{checks}　{parts}")
        if row and row["next_check"]:
            lines.append(f"  - 优先补充{CHECKS[row['next_check']]}的证据。同一版本补检仍须返回完整报告。")
        if row and row["preferences"]:
            lines.append(
                "  - 外观偏好　" + "、".join(CHECKS[k] + labels[v] for k, v in row["preferences"].items())
            )
    lines.append("")


def markdown(result):
    used = result["used"]
    lines = [
        "# 四轮小车决策记录",
        "",
        (
            f"**{REASONS[result['reason']]}**　"
            f"已合格 {len(result['accepted'])} 辆，目标 {result['limits']['target']} 辆。"
        ),
        "",
        "只有同一版本、同一次综合报告中的 13 个必检项全部通过，才可交付。阶段一不覆盖重力稳定性、四轮接地和平地直行。",
        "固定模板把红色车身和外观列为偏好。它们只用于比较已合格的车。",
        "",
    ]
    for x in result["accepted"]:
        path = f"accepted/{x['candidate_id']}-v{x['version']}.ldr"
        lines.append(f"- [打开合格模型]({path}) · [综合报告](reports/{x['request_id']}.json)")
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
        evidence = {"v0.2": "综合报告", "stage_one": "阶段一", None: "尚未验证"}[r["scope"]]
        lines.append(
            f"| {link} | {evidence} | {STATES[r['outcome']]} | {_list(r['failed'])} | {_list(r['pending'])} |"
        )
    lines.append("")
    _external_reports(lines, result)
    if result["requests"]:
        lines += [
            "## 待验证请求",
            "",
            "模型路径以本目录为起点。请让验证器返回完整 v0.2 报告，保留请求号、候选号和版本。",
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
                "| 动作 | 种子 | 保留件数 | 新增 token | 结果 |",
                "| --- | ---: | ---: | ---: | --- |",
            ]
        )
        for row in result["generations"]:
            action = "回滚" if row["action"] == "ROLLBACK" else "补采样"
            status = row.get("status") or ("未完成" if row.get("error") else "待检")
            lines.append(
                f"| {action} | {row['seed']} | {row['plan'].get('keep', 0)} | "
                f"{row.get('tokens', '—')} | {status} |"
            )
        lines.append("")
    lines.extend(
        [
            "## 本次用量",
            "",
            (
                f"检查 {used['checks']} 次，试装 {used['trials']} 次，回滚 {used['rollbacks']} 次，"
                f"补采样 {used['resamples']} 次，消耗 {used['tokens']} 个生成 token。"
            ),
            f"未导入的记录有 {len(result['invalid'])} 条。",
            "",
            "[查看逐次动作和复验数据](decision.json) · [查看候选与版本](pool.json)",
            "",
        ]
    )
    return "\n".join(lines)
