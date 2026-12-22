"""Shared CLI for integrated runs and the legacy manual exchange workflow."""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from decision.contract import read, report_diagnosis, require
from generators import CAP, FULL_CAP, resolve
from pipeline.controller import Engine, Limits
from pipeline.files import inputs, load, save
from requirements_parser import preferences

DEFAULT_PROMPT = "生成能在平地直行滚动的四轮小车，车身优先选红色。"


def parser(integrated=True):
    root = argparse.ArgumentParser(
        description="四轮车生成、验证与修复" if integrated else "BrickNet 四轮车决策器"
    )
    commands = root.add_subparsers(dest="command", required=True)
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
        run.add_argument("--generator", metavar="NAME", help="bricknet 或可信的 Python 模块名:工厂函数")
        run.add_argument("--body-color", help="车身主色偏好，覆盖从描述中识别的颜色")
        run.add_argument("--min-score", type=float, help="图文匹配参考阈值，默认 0.5")
        run.add_argument("--no-visual", action="store_true", help="仅运行 13 项必检")
    else:
        run.set_defaults(initial=0, generator=None)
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
            spec == prior["name"] or spec is None and prior["name"] == "bricknet",
            "继续任务需用 --generator 明确指定原生成器",
        )
    name = spec or "bricknet"
    sampler = resolve(name, weights)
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
    if args.tokens is None:
        args.tokens = max(2560, FULL_CAP * (args.initial + args.resamples) + CAP * args.rollbacks)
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
        preferred = preferences(
            prompt, color=args.body_color, min_score=args.min_score, no_visual=args.no_visual
        )
    engine = Engine(task, prompt or fallback, limits=limits, preferences=preferred)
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


def main(argv=None, *, integrated=True):
    args = parser(integrated).parse_args(argv)
    # Windows Bullet may fail to open an absolute OBJ path with non-ASCII
    # characters even when Python can read the file. Keep the same directory.
    original_root = os.environ.get("BRICKNET_DATA")
    if os.name == "nt" and original_root and not original_root.isascii():
        try:
            relative = os.path.relpath(original_root)
            if relative.isascii():
                os.environ["BRICKNET_DATA"] = relative
        except ValueError:
            pass  # Different drive, keep the explicit setting.
    try:
        if args.command == "assess":
            data = report_diagnosis(read(args.request), read(args.report))
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        if args.command == "run":
            folder, engine = _start(args)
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
        if args.command == "run":
            folder.mkdir(parents=True, exist_ok=False)
        if integrated:
            from pipeline.runtime import drive

            print("任务目录", folder.resolve(), flush=True)
            engine.on_event = _progress
            result = drive(engine, folder)
        else:
            result = engine.run()
            save(folder, engine)
        # These pages show immutable local trials. Importing an external
        # report on a second computer must not require collision meshes.
        if args.compare:
            from pipeline.compare import emit

            pages = emit(engine, folder)
            engine.state["comparisons"] = [p.name for p in pages]
            save(folder, engine)
            for page in pages:
                print(page.resolve())
        print(
            f"{result['status']}  {result['reason']}  候选 {len(result['candidates'])}  "
            f"合格 {len(result['accepted'])}  待回报 {len(result['requests'])}"
        )
        print((folder / "README.md").resolve())
        if result["generator_error"]:
            print(result["generator_error"], file=sys.stderr)
            return 2
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        print(f"任务未完成。{exc}", file=sys.stderr)
        return 2
    finally:
        if original_root is not None:
            os.environ["BRICKNET_DATA"] = original_root
