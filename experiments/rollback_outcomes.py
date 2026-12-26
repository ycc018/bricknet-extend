"""Trace archived local hits to whole-car outcomes, before and after bounded mechanical edits."""

import argparse
from hashlib import sha256
from pathlib import Path

from decision.contract import read, require, REQUIRED
from decision.experience import archive, SCORES_HASH
from decision.generation import decode
from decision.repairability import RepairStudy
from decision.rescore import samples, RAW_HASH
from pipeline.controller import Limits
from pipeline.files import _json, _write
from verifier import load_config
from .vehicle_study import _case, _digest, _export


def _pairs():
    stage = archive()
    require(stage["source_sha256"] == RAW_HASH and stage["config"] == load_config(),
            "初筛记录与采样归档或验证配置不一致")
    for raw, hit in zip(samples(), stage["observations"], strict=True):
        require(
            all(raw[k] == hit[k] for k in ("case", "arm", "seed", "keep", "tokens"))
            and sha256(raw["original"].encode()).hexdigest() == hit["source"],
            "续写的原车、种子或切点与初筛结果不符",
        )
        yield raw, hit


def parents():
    """Use each of the original cars once, regardless of either cut's outcome."""
    items = {}
    for raw, hit in _pairs():
        case = hit["case"]
        if case in items:
            require(items[case]["source"] == hit["source"], "同一原车编号指向不同序列")
            continue
        model = RepairStudy(raw["original"]).ldr
        items[case] = dict(ldr=model, sha=sha256(model.encode()).hexdigest(), case=case, source=hit["source"])
    for i, key in enumerate(sorted(items), 1):
        yield dict(id=f"{i:02}", **items[key])


def inputs():
    """Reconstruct in archive order. No draw from a later seed can replace a failed one."""
    count = 0
    for raw, hit in _pairs():
        if hit["result"] != "PROGRESS":
            continue
        decoded = decode(dict(continuation=raw["suffix"], tokens=raw["tokens"], truncated=raw["truncated"]),
                         raw["original"], raw["keep"])
        require("ldr" in decoded, "初筛命中无法还原")
        count += 1
        model = decoded["ldr"]
        yield dict(id=f"{count:02}", ldr=model, sha=sha256(model.encode()).hexdigest(),
                   **{k: hit[k] for k in ("case", "arm", "seed", "scope", "keep", "tokens", "source")})


def transition(row):
    for state, score in (("original", "original_checks"), ("final", "final_checks")):
        require(row[state] in ("ELIGIBLE", "INCOMPLETE", "FAILED")
                and 0 <= row[score] <= len(REQUIRED)
                and (row[state] == "ELIGIBLE") == (row[score] == len(REQUIRED)), "整车验收和检查数量不符")
    if row["original"] == "ELIGIBLE":
        require(row["final"] == "ELIGIBLE", "不得放弃已通过的版本")
        return "direct"
    if row["final"] == "ELIGIBLE":
        return "recovered"
    return "incomplete" if row["final"] == "INCOMPLETE" else "failed"


def run(folder, *, ids=None, resume=False, control=False):
    folder = Path(folder)
    items = {item["id"]: item for item in (parents() if control else inputs())}
    keys = list(items if ids is None else ids)
    require(keys and len(keys) == len(set(keys)) and set(keys) <= items.keys(), "样本编号无效")
    manifest = dict(version=1, trials=5, archive=RAW_HASH, scores=SCORES_HASH, code=_digest(), ids=keys,
                    evaluation=sha256(Path(__file__).read_text("utf8").encode()).hexdigest(),
                    all_draws=len(archive()["observations"]), mode="parent" if control else "suffix",
                    all_inputs=len(items))
    if folder.exists():
        require(resume and (folder / "study.json").is_file() and read(folder / "study.json") == manifest,
                "已有目录。续跑需要相同的输入、预算和实现")
    else:
        folder.mkdir(parents=True)
        _json(folder / "study.json", manifest)
    limits = Limits(external_first=True, mechanical=True, trials=manifest["trials"], checks=manifest["trials"] + 1)
    cases = []
    for key in keys:
        item = items[key]
        path = folder / "originals" / (key + ".ldr")
        require(not path.is_symlink() and path.resolve().is_relative_to(folder.resolve())
                and (folder / key).resolve().is_relative_to(folder.resolve()), "样本路径无效")
        require(not path.exists() or path.read_text("utf8") == item["ldr"], "原始装配发生变化")
        _write(path, item["ldr"])
        prompt = f'原车 {item["case"]}'
        if not control:
            prompt += f' · 保留 {item["keep"]} 件 · 续写种子 {item["seed"]}'
        row = _case(folder / key, key, dict(path=path, prompt=prompt), limits)
        require(row["source_sha256"] == item["sha"], "输入与首版报告不是同一装配")
        row.update({k: v for k, v in item.items() if k not in ("sha", "id", "ldr")})
        row["transition"] = transition(row)
        cases.append(row)
        print(key, row["transition"], row["original_checks"], row["final_checks"], flush=True)
    if control:
        title = "不回滚，原车能直接修好吗？"
        note = f'归档包含 {len(items)} 辆原车。每辆只送验一次原始装配，不调用生成器。'
    else:
        title = "回滚续写能通过整车检查吗？"
        note = (f'归档中的 {manifest["all_draws"]} 次续写有 {len(items)} 次初筛命中。'
                f'本页复验其中 {len(keys)} 次。表中的原车指回滚续写完成、尚未机械改装的版本。'
                '多次续写可能来自同一辆车。')
    return _export(folder, manifest, cases, title=title, note=note + "每份装配最多五次机械修改，不补采样。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="复验归档中所有通过初筛的续写")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--control", action="store_true", help="仅复验对应的原车，不续写")
    args = parser.parse_args()
    print(run(args.out, resume=args.resume, control=args.control)["summary"])
