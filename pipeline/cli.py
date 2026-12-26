"""Shared CLI for integrated runs and the legacy manual exchange workflow."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from decision.contract import read, report_diagnosis, require
from generators import resolve
from pipeline.controller import Engine, Limits
from pipeline.display import link_comparisons, present, preview
from pipeline.files import inputs, load, save
from pipeline.renderers import resolve as resolve_renderer
from pipeline.summary import selection_counts
from requirements_parser import preferences

DEFAULT_PROMPT = "生成能在平地直行滚动的四轮小车，车身优先选红色。"


def parser(integrated=True):
    root = argparse.ArgumentParser(
        description="四轮车生成、验证与修复" if integrated else "BrickNet 四轮车决策器"
    )
    commands = root.add_subparsers(dest="command", required=True)
    if integrated:
        from .doctor import arguments
        arguments(commands.add_parser("doctor", help="离线检查依赖、模型路径和可用功能"))
    run = commands.add_parser("run", help="新建任务并处理一批生成结果")
    run.add_argument("paths", nargs="*", type=Path, help="一个或多个 .path / .ldr / .jsonl")
    run.add_argument("--out", type=Path, help="新建的任务目录")
    run.add_argument("--prompt", help="原始生成描述。启用模型时须明确提供或由 JSONL 提供")
    run.add_argument("--weights", type=Path, help="本地权重根目录")
    run.add_argument("--compare", action="store_true", help="用本地碰撞网格生成离线三维对照页")
    run.add_argument("--history", type=Path, nargs="+", default=[], help="之前运行的一个或多个任务目录")
    run.set_defaults(integrated=integrated, external_first=integrated)
    if integrated:
        run.add_argument("--count", type=int, dest="initial", help="首批采样次数，只有描述时默认 1 次")
        run.add_argument("--generator", metavar="NAME", help="bricknet、builder、hybrid、guided 或可信的 Python 模块名:工厂函数")
        run.add_argument("--body-color", help="车身主色偏好，覆盖从描述中识别的颜色")
        run.add_argument("--min-score", type=float, help="图文匹配参考阈值，默认 0.5")
        run.add_argument("--visual-prompt", help="单独指定图文评分描述，例如原需求的英语译文")
        run.add_argument("--no-visual", action="store_true", help="仅运行 13 项必检")
        run.add_argument("--prefer-visual", action="store_true", help="外观不符或视角分歧时，用剩余补采样次数选优")
    else:
        run.set_defaults(initial=0, generator=None, prefer_visual=False)
        run.add_argument("--external-first", action="store_true", help="首轮直接发 v0.2 请求，无需本地阶段一")
    run.add_argument("--target", type=int, default=1)
    run.add_argument("--trials", type=int, default=500, help="全任务试装上限")
    run.add_argument("--checks", type=int, default=250, help="含阶段一复验和综合请求的总上限")
    run.add_argument("--seconds", type=float, default=900, help="主动运行秒数，按操作边界判断")
    run.add_argument("--tokens", type=int, help="首批、续写及补采样共享的新增 token 预算")
    run.add_argument("--rollbacks", type=int, default=0, help="允许调用本地模型续写的次数")
    run.add_argument("--resamples", type=int, default=0, help="允许整车补采样的次数")
    run.add_argument("--seed", type=int, default=7201)
    run.add_argument("--objective", choices=("per_token", "one_try"), default="per_token")
    run.add_argument("--mechanical", action="store_true", help="允许新建机械改装版本并整车复验，保留原车")
    run.add_argument("--paint", action="store_true", help="允许按指定主色给可识别车身件换色，复验后选优")
    run.add_argument("--keep-tyres", action="store_true", help="保持轮胎型号")
    run.add_argument("--min-studs", action="store_true", help="禁止减少任一支座原有凸点连接数")
    run.add_argument("--protected", type=int, nargs="+", default=[], help="不得随子树移动的原车零件号")
    run.add_argument("--removable", type=int, nargs="+", default=[], help="可移除的末端挡泥板编号")
    resume = commands.add_parser("resume", help="导入整份综合报告，或在有新证据时补检")
    resume.add_argument("folder", type=Path)
    resume.add_argument("--reports", nargs="+", type=Path, default=[])
    resume.add_argument("--recheck", metavar="CANDIDATE")
    resume.add_argument("--evidence", help="同版本的补检新依据")
    resume.add_argument("--weights", type=Path)
    resume.add_argument("--generator", help="继续调用自定义生成器时需再次明确指定")
    resume.add_argument("--compare", action="store_true", help="从已保存的候选重建三维对照页")
    page = commands.add_parser("report", help="从已保存的任务重建离线结果页和入选车辆的 GLB")
    page.add_argument("folder", type=Path)
    gallery = commands.add_parser("gallery", help="为目录下所有任务创建离线总览，保留未通过的任务")
    gallery.add_argument("folder", type=Path)
    gallery.add_argument("--zip", dest="archive", type=Path, help="同时导出一个新的离线展示压缩包")
    gallery.add_argument("--include-study", action="store_true", help="链接并打包总览目录中的 comparison.html 对照页")
    review = commands.add_parser("review", help="从已结束的任务更新待实物验证名单，不调用生成器或重检")
    review.add_argument("folder", type=Path)
    refit = None
    if integrated:
        refit = commands.add_parser("refit", help="保留车身，给适配的卡扣轮或销轴轮换双轴，在新任务中整车复验")
        refit.add_argument("folder", type=Path)
        refit.add_argument("--out", type=Path, help="独立的改装复验目录")
        refit.set_defaults(compare=False)
    render = commands.add_parser("render", help="为最终入选版本补图或重试，不重新验证")
    render.add_argument("folder", type=Path)
    render.add_argument("--force", action="store_true", help="重画已有高清图，保留旧目录")
    show = commands.add_parser("preview", help="单独查看候选标准图，不参与评分")
    show.add_argument("folder", type=Path)
    show.add_argument("--candidate", required=True, help="候选号，如 C01")
    show.add_argument("--version", type=int, help="省略时取该候选当前版本")
    for sub in (run, resume, review, render, show, refit):
        if sub is None:
            continue
        backend = sub.add_mutually_exclusive_group()
        if sub in (run, resume, review, refit):
            backend.add_argument(
                "--render",
                dest="renderer",
                action="store_const",
                const="renderer",
                help="正式合格时出高清图，只有待实物验证候选时出标准预览",
            )
        backend.add_argument("--renderer", help="显式指定兼容的可信 Python 模块名")
        sub.set_defaults(renderer="renderer" if sub in (render, show) else None)
        sub.add_argument("--render-python", type=Path, help="指定独立渲染环境的 Python 路径")
        sub.add_argument("--render-timeout", type=int, default=3600, help="单次出图的最长秒数")
        sub.add_argument("--render-device", type=str.lower, choices=("gpu", "cpu"), default="cpu")
        sub.add_argument(
            "--render-views",
            choices=("perspective", "all"),
            default="perspective",
            help="只要主图或一次导出全部六视角",
        )
        sub.add_argument("--render-background", choices=("studio", "white", "transparent"), default="studio")
    assess = commands.add_parser("assess", help="只检查一份请求和报告，不更新任务状态")
    assess.add_argument("request", type=Path)
    assess.add_argument("report", type=Path)
    return root


def _bind(engine, spec, weights):
    limits = engine.limits
    if engine.state["status"] == "DELIVERED" or not any(
        engine.used[k] < getattr(limits, k) for k in ("initial", "rollbacks", "resamples")
    ):
        return
    prior = engine.state.get("generator")
    if prior:
        require(
            spec == prior["name"] or spec is None and prior["name"] in ("bricknet", "builder", "hybrid", "guided"),
            "继续任务需用 --generator 明确指定原生成器",
        )
    name = spec or (prior["name"] if prior else "bricknet")
    sampler = resolve(name, weights)
    if name in ("builder", "hybrid", "guided"):
        from generators.builder import Builder, describe
        from requirements_parser import PALETTE

        describe(engine.pool.state["prompt"])
        color = (engine.pool.state.get("preferences") or {}).get("body_color", {}).get("value")
        if name == "builder":
            sampler = Builder(color=color)
            require(limits.initial + limits.resamples <= 2, "结构化生成支持长、短两种轴距，首批与补采样总数不能超过 2")
        elif color:
            sampler = type(sampler)(weights, color=color)
        require(not color or sampler.color in PALETTE, "该生成方式仅支持红、黄、蓝、绿、黑、白、灰、橙")
    if limits.rollbacks:
        require(sampler.supports_prefix, "该生成器不支持回滚续写，请使用 --resamples 补采样")
    if prior:
        require(prior["identity"] == sampler.identity, "生成器版本或权重已变化，请新建任务")
    engine.sampler = sampler
    engine.state["generator"] = {
        "name": name,
        "identity": sampler.identity,
        "supports_prefix": sampler.supports_prefix,
    }


def _start(args):
    task = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:12]
    folder = args.out or Path("output") / ("pipeline" if args.integrated else "decision") / task
    require(not folder.exists(), "输出目录已经存在。请使用新目录，或用 resume 继续该任务")
    if args.integrated:
        require(not args.paths or args.initial is None, "文件回放与 --count 首批生成只能选一种")
        require(args.initial is None or args.initial > 0, "首批生成次数必须为正整数")
        args.initial = 0 if args.paths else (args.initial or 1)
    if args.prefer_visual:
        require(not args.no_visual, "外观补采样需要启用视觉验证")
    limits = Limits(**{name: getattr(args, name) for name in Limits.__dataclass_fields__})
    require(
        args.paths or limits.initial or limits.resamples > 0, "需要至少一个输入文件，或明确给出补采样次数"
    )
    models, invalid, caption = inputs(args.paths)
    if args.prompt and caption:
        require(args.prompt.strip() == caption, "指定描述与原始描述不符")
    prompt = args.prompt or caption
    if limits.initial or limits.rollbacks or limits.resamples:
        require(prompt and prompt.strip(), "调用生成器需要原始描述 --prompt")
    if limits.protected or limits.removable:
        require(len(models) == 1 and models[0][2], "按编号授权需要单个有效的装配序列")
        n = len(models[0][1].splitlines())
        require(all(i < n for i in [*limits.protected, *limits.removable]), "零件编号越界")
    preferred = None
    fallback = DEFAULT_PROMPT
    if args.integrated:
        fallback = "四轮小车，能在平地直行滚动。"
        preferred = preferences(prompt, color=args.body_color,
                                min_score=args.min_score, no_visual=args.no_visual)
        if args.visual_prompt is not None:
            require(not args.no_visual, "--visual-prompt 需要启用图文评分")
            require(prompt and prompt.strip() and args.visual_prompt.strip(), "原始描述与图文描述都不能为空")
            preferred["appearance"]["description"] = args.visual_prompt.strip()
    engine = Engine(task, prompt or fallback, limits=limits, preferences=preferred)
    if args.paths:
        engine.state["input_files"] = [path.name for path in args.paths]
    _bind(engine, args.generator, args.weights)
    engine.state["invalid"].extend(invalid)
    for source, ldr, sequence in models:
        engine.add(source, ldr, sequence)
    for prior in args.history:
        engine.import_history(load(prior).snapshot())
    return folder, engine


def _progress(event):
    action = event["action"]
    car = f"{event.get('candidate_id')} v{event.get('version')}"
    if action in ("GENERATE", "RESAMPLE", "ROLLBACK"):
        what = {"GENERATE": "首批生成", "RESAMPLE": "整车补采样", "ROLLBACK": f"{car} 回滚续写"}[action]
        print(f"{what}　种子 {event['seed']}", flush=True)
    elif action in ("VERIFY", "RECHECK") and "request_id" in event:
        print(f"排入综合验证　{car}", flush=True)
    elif action == "REPORT":
        print(f"综合报告　{car}　{event['outcome']}", flush=True)
    elif action == "LOCAL_REPAIR":
        print(f"局部试装　{car}　共 {event['trials']} 次，保留 {event['variants']} 个版本", flush=True)
    elif action == "VISUAL_RETRY":
        print(f"保留机械合格车　{car}，外观有差异，用剩余补采样次数尝试选优", flush=True)
    elif action == "MECHANICAL_EDIT":
        from decision.catalog import ACTIONS
        print(f"新版本　{car}　{ACTIONS[event['operation']]}，重新验证", flush=True)
    elif action == "REVERT_EDIT":
        print(f"复验未改善，恢复　{car}", flush=True)


def _print_display(folder, items):
    labels = {"READY": "已出图", "PENDING": "待渲染", "FAILED": "渲染失败", "RUNNING": "渲染中"}
    for item in items:
        label = "高清" if item["quality"] == "high" else "标准预览"
        detail = (
            (folder / item["image_path"]).resolve()
            if item.get("image_path")
            else item.get("error") or item.get("reason", "")
        )
        print(f"{label}　{item['candidate_id']} v{item['version']}　{labels[item['status']]}　{detail}")
        if item.get("scene_path"):
            print("Blender 场景", (folder / item["scene_path"]).resolve())


def _print_review(folder, result):
    rows = result["review_candidates"]
    print(f"待实物验证 {len(rows)} 辆，不计入正式合格数。")
    if rows:
        print("12/13 项通过，推行仿真假设车轮不脱落。仍需实测卡扣防脱力。")
        for row in rows:
            score = row["appearance_score"]
            label = f"图文均分 {score:.3f}" if score is not None else "暂无图文均分"
            print(f"{row['candidate_id']} v{row['version']}　{label}　{row['model_path']}")
    if result.get("review_preview"):
        _print_display(folder, [result["review_preview"]])


def _publish_page(folder):
    # A missing local mesh or read-only output should not invalidate a completed check.
    from pipeline.dashboard import publish

    try:
        print("离线结果页", publish(folder))
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError) as exc:
        print(f"未能更新结果页，请查看 README.md。{exc}", file=sys.stderr)


def main(argv=None, *, integrated=True):
    args = parser(integrated).parse_args(argv)
    try:
        if args.command == "doctor":
            from .doctor import report
            return report(args)
        if args.command == "assess":
            data = report_diagnosis(read(args.request), read(args.report))
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        if args.command == "gallery":
            from pipeline.gallery import build as build_gallery

            if args.archive:
                from pipeline.portable import package
                print(package(args.folder, args.archive, include_study=args.include_study))
                print((args.folder / "index.html").resolve())
                return 0
            print(build_gallery(args.folder, include_study=args.include_study))
            return 0
        if args.command == "report":
            from pipeline.dashboard import publish

            print(publish(args.folder))
            return 0
        renderer = resolve_renderer(args)
        if args.command in ("render", "preview"):
            folder = args.folder
            engine = load(folder)
            if args.command == "preview":
                items = [preview(folder, engine, args.candidate, renderer=renderer, version=args.version)]
            else:
                require(engine.state["status"] == "DELIVERED", "尚未完成最终选优，没有可渲染的交付版本")
                result = present(folder, engine, renderer=renderer, retry=True, force=args.force)
                items = result["display"]
                if integrated:
                    _publish_page(folder)
            _print_display(folder, items)
            return 0 if all(item["status"] == "READY" for item in items) else 2
        if args.command == "review":
            folder = args.folder
            engine = load(folder)
            require(engine.state["status"] == "STOPPED", "仅适用于已停止且未完成正式交付的任务")
            result = present(folder, engine, renderer=renderer)
            _print_review(folder, result)
            if integrated:
                _publish_page(folder)
            print((folder / "README.md").resolve())
            return 2 if result.get("review_preview", {}).get("status") == "FAILED" else 0
        if args.command == "run":
            folder, engine = _start(args)
        elif args.command == "refit":
            from pipeline.refit import build

            task = datetime.now().strftime("%Y%m%d-%H%M%S-refit-") + uuid4().hex[:12]
            folder = args.out or args.folder.parent / task
            require(
                not folder.resolve().is_relative_to(args.folder.resolve()), "请将改装任务保存在原任务目录之外"
            )
            engine = build(load(args.folder), task)
            for row in engine.state["axle_refits"]:
                print(
                    f"双轴改装　原车 {row['source_candidate']} v{row['source_version']} → {row['candidate_id']}"
                )
            for item in engine.state["invalid"]:
                print(f"跳过 {item['source']}　{item['reason']}")
        else:
            folder = args.folder
            engine = load(folder)
            _bind(engine, args.generator, args.weights)
            require(bool(args.evidence) == bool(args.recheck), "--recheck 和 --evidence 必须同时提供")
            for path in args.reports:
                if not engine.receive(read(path)):
                    print(f"忽略过期、重复或不匹配的报告 {path.name}", file=sys.stderr)
            if args.recheck:
                engine.recheck(args.recheck, args.evidence)
        if args.command in ("run", "refit"):
            folder.mkdir(parents=True, exist_ok=False)
        if engine.state["status"] == "DELIVERED":
            result = present(folder, engine, renderer=renderer)
        elif integrated:
            from pipeline.runtime import drive

            print("任务目录", folder.resolve(), flush=True)
            engine.on_event = _progress
            result = drive(engine, folder, renderer=renderer)
        else:
            engine.run()
            save(folder, engine)
            result = present(folder, engine, renderer=renderer)
        # These pages show immutable local trials. Importing an external
        # report on a second computer must not require collision meshes.
        if args.compare:
            from pipeline.compare import emit

            pages = emit(engine, folder)
            result = link_comparisons(folder, engine, pages)
            for page in pages:
                print(page.resolve())
        print(
            f"{result['status']}  {result['reason']}  候选 {len(result['candidates'])}  "
            f"{selection_counts(result)}  待回报 {len(result['requests'])}"
        )
        _print_display(folder, result.get("display", []))
        if result["review_candidates"]:
            _print_review(folder, result)
        if integrated:
            _publish_page(folder)
        print((folder / "README.md").resolve())
        if result["generator_error"]:
            print(result["generator_error"], file=sys.stderr)
            return 2
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        print(f"任务未完成。{exc}", file=sys.stderr)
        return 2
