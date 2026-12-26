"""Replay an entire fixed BrickNet batch. Do not replace incomplete samples."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from decision.contract import read, require
from decision.generation import decode
from generators.bricknet import FULL_CAP, PARAMS, REFERENCE_FILES, BrickNetSampler, _draw, _network
from generators.hybrid import BODY_CAP, assemble, prepare
from generators.guided import prepare as prepare_guided
from pipeline.controller import Limits
from pipeline.files import _json, _write
from .vehicle_study import _case, _digest, _export

ARCHIVE = Path(__file__).with_name("fresh40.jsonl.gz")
HYBRID_ARCHIVE = Path(__file__).with_name("hybrid40.jsonl.gz")
GUIDED_ARCHIVE = Path(__file__).with_name("guided40.jsonl.gz")
PROMPTS = (
    "A compact blue car with a flat hood and a white roof on four black tires.",
    "A small yellow pickup with a single cabin, a flat open cargo bed and four wheels.",
    "A red two-seat go-kart with a steering wheel and four rubber tires.",
    "A simple green four-wheeled vehicle with two axles and a sloped windshield.",
    "A low orange racing car with a small rear wing and four black wheels.",
)
BATCH = 4
DRAWS = [(971001 + i, p) for i, p in enumerate(PROMPTS * 2)]


def _item(seed, prompt, hybrid, guided=False):
    require(not (hybrid and guided), "混合与预装部件的采样配置独立")
    if not (hybrid or guided):
        return dict(base=prompt.strip() + "\n", forced="")
    spec = (prepare_guided if guided else prepare)(prompt, seed)
    return dict(base=spec["caption"] + "\n" + spec["prefix"], forced="", prompt=prompt)


def generate(net, tok, *, hybrid=False, guided=False):
    for seed, prompt in DRAWS:
        item = _item(seed, prompt, hybrid, guided)
        items = [dict(item) for _ in range(BATCH)]
        rows = _draw(net, tok, items, seed, cap=BODY_CAP if hybrid or guided else FULL_CAP)
        print(seed, [r["tokens"] for r in rows], flush=True)
        yield from rows


def _validate(rows, hybrid=False, guided=False):
    require(len(rows) == len(DRAWS) * BATCH, "必须保留完整批次")
    cap = BODY_CAP if hybrid or guided else FULL_CAP
    items = [_item(s, p, hybrid, guided) for s, p in DRAWS]
    for index, raw in enumerate(rows):
        seed, prompt = DRAWS[index // BATCH]
        require(
            isinstance(raw, dict)
            and raw.get("seed") == seed
            and raw.get("slot") == index % BATCH
            and all(raw.get(k) == v for k, v in items[index // BATCH].items())
            and raw.get("forced") == ""
            and raw.get("paid") == 0
            and raw.get("params") == PARAMS
            and raw.get("cap") == cap
            and type(raw.get("truncated")) is bool
            and type(raw.get("tokens")) is int
            and 0 < raw["tokens"] <= cap
            and (not raw["truncated"] or raw["tokens"] == cap)
            and isinstance(raw.get("continuation"), str)
            and "ldr" not in raw
            and "rejected" not in raw,
            f"第 {index + 1} 条采样记录不符合预定配置",
        )
    return rows


def save(path, samples, *, hybrid=False, guided=False):
    path = Path(path)
    require(not path.exists(), "拒绝覆盖已有样本文件")
    rows = _validate(list(samples), hybrid, guided)
    raw = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(gzip.compress(raw.encode(), mtime=0))


def read_draws(path, *, hybrid=False, guided=False):
    with gzip.open(path, "rt", encoding="utf-8") as src:
        return _validate([json.loads(line) for line in src], hybrid, guided)


def run(folder, *, data=None, resume=False, hybrid=False, guided=False):
    folder, data = (
        Path(folder),
        Path(data or (GUIDED_ARCHIVE if guided else HYBRID_ARCHIVE if hybrid else ARCHIVE)),
    )
    rows = read_draws(data, hybrid=hybrid, guided=guided)
    cap = BODY_CAP if hybrid or guided else FULL_CAP
    trials = 5
    limits = Limits(external_first=True, mechanical=True, trials=trials, checks=trials + 1)
    manifest = dict(
        version=1,
        generated=len(rows),
        batch_size=BATCH,
        params=PARAMS,
        trials=trials,
        prompts=list(PROMPTS),
        seeds=[s for s, _ in DRAWS],
        generator="guided" if guided else "hybrid" if hybrid else "bricknet",
        cap=cap,
        new_tokens=sum(r["tokens"] for r in rows),
        weights=REFERENCE_FILES,
        archive_sha256=sha256(data.read_bytes()).hexdigest(),
        code=_digest(),
        evaluation=sha256(Path(__file__).read_text(encoding="utf8").encode()).hexdigest(),
    )
    if folder.exists():
        require(
            resume and (folder / "study.json").is_file() and read(folder / "study.json") == manifest,
            "实验目录存在。续跑需要同一批次、预算和实现",
        )
    else:
        folder.mkdir(parents=True)
        _json(folder / "study.json", manifest)
    cases, skipped = [], []
    for n, raw in enumerate(rows, 1):
        key = f"{n:02}"
        prompt = DRAWS[(n - 1) // BATCH][1]
        setup = prepare_guided if guided else prepare
        candidate = assemble(setup(prompt, raw["seed"]), raw) if hybrid or guided else raw
        out = decode(candidate, cap=cap)
        meta = dict(id=key, seed=raw["seed"], slot=raw["slot"], tokens=raw["tokens"], prompt=prompt)
        if hybrid or guided:
            design = candidate["design"]
            if guided:
                meta["fixed"] = design["fixed"]
            meta.update(
                proposed=design.get("proposed"),
                attached=design.get("attached"),
                wheelbase_ldu=design["wheelbase_ldu"],
            )
        if "error" in out:
            skipped.append(dict(**meta, error=out["error"]))
            print(key, out["error"], flush=True)
            continue
        path = folder / "originals" / (key + ".ldr")
        require(path.resolve().is_relative_to(folder.resolve()) and not path.is_symlink(), "装配路径越界")
        require(
            not path.exists() or path.read_text(encoding="utf-8") == out["ldr"], "原始装配与采样记录不一致"
        )
        _write(path, out["ldr"])
        require((folder / key).resolve().is_relative_to(folder.resolve()), "实验目录无效")
        result = _case(folder / key, key, dict(path=path, prompt=meta["prompt"]), limits)
        cases.append(result | meta)
        print(
            f"{key}  {result['original_checks']:2} → {result['final_checks']:2}   {result['status']}",
            flush=True,
        )
    return _export(
        folder,
        manifest,
        cases,
        skipped=skipped,
        title="预装部件评估" if guided else "混合生成评估" if hybrid else "新提示词采样评估",
        note=(
            "固定底盘和已知部件，模型至少再装入四个新车身件才送验。"
            if guided
            else "固定双轴底盘，仅由 BrickNet 生成上部车身。未取得至少四个车身件的尝试也计入分母。"
            if hybrid
            else ""
        )
        + "固定五条新描述，每条分两批采样，每批四个。保留所有失败记录，计算通过比例时分母始终是全部生成次数。",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="用固定生成记录测试机械改装，默认离线回放")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--hybrid", action="store_true", help="使用混合生成的固定批次")
    modes.add_argument("--guided", action="store_true", help="使用预装部件的固定批次")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--generate", action="store_true", help="使用 CUDA 重新采样到指定的全新 --data 文件")
    args = parser.parse_args()
    flags = dict(hybrid=args.hybrid, guided=args.guided)
    if args.generate:
        require(
            args.data and not args.data.exists() and not args.out.exists(),
            "重新采样请指定新的 --data 文件和 --out 目录",
        )
        sampler = BrickNetSampler()
        require(sampler.reference_compatible(), "模型或采样参数与对照组不同")
        save(args.data, generate(*_network(sampler.root), **flags), **flags)
    result = run(args.out, data=args.data, resume=args.resume, **flags)
    print(result["summary"], "解码失败", len(result["skipped"]))
