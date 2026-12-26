"""Reconcile the diagnostic catalog, paired generations and targeted controls."""
import argparse
from dataclasses import asdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from decision.catalog import RULES, OPERATORS, ACTIONS
from decision.contract import REQUIRED, loads, read, require
from .vehicle_cohorts import cohort
from .vehicle_faults import samples
from .vehicle_study import summarize
from .vehicle_visuals import MODES, index, stats

HERE = Path(__file__).parent
GENERATORS = {"bricknet": "自由生成", "hybrid": "混合生成", "guided": "预装部件"}
COHORTS = {"dev": "开发组", "holdout": "新描述组"}
VEHICLES = {"car": "轿车", "pickup": "皮卡", "sport": "跑车", "kart": "卡丁车", "police": "警车"}
TESTS = {
    "CONTROL": "正常车",
    "REPLACE_BEARING": "错用十字孔支承",
    "DEDUPLICATE": "重复放置",
    "ADD_WHEEL": "缺少一个轮组",
    "ADD_TYRE": "缺少一条轮胎",
}


def examples():
    controls = gzip.decompress((HERE / "vehicle-controls.example.json.gz").read_bytes())
    return (read(HERE / "vehicle-visuals.example.json"), read(HERE / "vehicle-holdout.example.json"),
            loads(controls.decode("utf8")))


def _diagnosis(row, limit):
    codes, ops = row["diagnoses"], row["operations"]
    require(isinstance(codes, list) and len(set(codes)) == len(codes) and set(codes) <= RULES.keys()
            and isinstance(ops, list) and len(ops) <= limit and set(ops) <= ACTIONS.keys(),
            "诊断标签重复、未登记或动作超出预算")
    for k in ("original", "final"):
        value = row[k + "_checks"]
        require(type(value) is int and 0 <= value <= len(REQUIRED)
                and row[k] in ("FAILED", "INCOMPLETE", "ELIGIBLE")
                and (row[k] == "ELIGIBLE") == (value == len(REQUIRED)), "必检数量与状态不一致")
    require(not codes or row["original"] == "FAILED", "明确故障与首份报告的结论不符")
    require(all(re.fullmatch("[0-9a-f]{64}", row[k + "_sha256"]) for k in ("source", "final"))
            and row["status"] in ("STOPPED", "DELIVERED")
            and (row["status"] == "DELIVERED") == (row["final"] == "ELIGIBLE")
            and type(row["reverts"]) is int and 0 <= row["reverts"] <= len(ops)
            and row["reports"] == len(ops) + 1
            and 1 <= row["version"] <= row["reports"], "装配摘要、复验记录或动作不一致")
    return dict(before=row["original_checks"], after=row["final_checks"], codes=codes,
                operations=ops, reverts=row["reverts"], source=row["source_sha256"],
                result=row["final_sha256"], initial=row["original"], unresolved=row["unresolved"])


def _batch(doc, name):
    plan = cohort(name)
    setups, pairs = doc["manifests"], doc["pairs"]
    require(set(setups) == set(MODES) == set(doc["summary"])
            and len({s["code"] for s in setups.values()}) == 1
            and len({s["evaluation"] for s in setups.values()}) == 1
            and all(s.get("cohort", "dev") == name and s["trials"] == 5 for s in setups.values()),
            "三组采样需要同一批输入、版本和预算")
    for mode in MODES:
        rows = [pair[mode] for pair in pairs]
        cases = [r for r in rows if "error" not in r]
        # Reuse the paired study's identity checks, including all unassembled draws.
        indexed = index(dict(manifest=setups[mode], cases=cases, summary=summarize(cases),
                             skipped=[r for r in rows if "error" in r]), mode)
        require(doc["summary"][mode] == stats(rows), "与逐次记录汇总不一致")
        for pair, (key, row) in zip(pairs, indexed.items(), strict=True):
            require(pair["id"] == key and all(pair[k] == row[k] for k in ("id", "prompt", "seed", "slot")),
                    "编号、描述、种子或批内位置不符")
            if "error" in row:
                require(not any(k in row for k in ("diagnoses", "operations", "original_checks", "final_checks")),
                        "未装配样本不能带诊断")
                detail = dict(before=None, after=None, codes=[], operations=[], reverts=0, error=row["error"])
            else:
                detail = _diagnosis(row, setups[mode]["trials"])
            yield dict(group=name, mode=mode, id=key, label=plan.labels[plan.prompts.index(row["prompt"])],
                       seed=row["seed"], slot=row["slot"] + 1, **detail)


def _controls(groups):
    require(len(groups) == 4 and len({d["manifest"]["code"] for d in groups}) == 1,
            "需要同一版四个目标位置的对照实验")
    for offset, doc in enumerate(groups):
        m, cases = doc["manifest"], doc["cases"]
        inputs = list(samples(offset=offset))
        require(m["offset"] == offset and m["trials"] == 1 and not doc["skipped"]
                and m["ids"] == [r["id"] for r in inputs] and len(cases) == len(inputs)
                and doc["summary"] == summarize(cases) | dict(total_attempts=len(cases), decode_errors={}),
                "单故障样本不完整、重复或统计不符")
        for example, row in zip(inputs, cases, strict=True):
            detail = _diagnosis(row, 1)
            expected = [] if row["fault"] == "CONTROL" else [row["fault"]]
            require(all(example[k] == row[k] for k in ("id", "kind", "wheelbase", "fault"))
                    and sha256(example["ldr"].encode()).hexdigest() == detail["source"]
                    and type(row["restored"]) is bool
                    and row["expected_action"] is (detail["operations"] == expected),
                    "参考装配、目标故障或操作不一致")
            yield dict(id=row["id"], offset=offset, label=VEHICLES[row["kind"]], wheelbase=row["wheelbase"],
                       fault=row["fault"], restored=row["restored"], expected=row["expected_action"], **detail)


def compare(dev, holdout, controls):
    return dict(rules={k: asdict(v) | {"actions": list(v.actions)} for k, v in RULES.items()},
                operators=OPERATORS, actions=ACTIONS, tests=TESTS, groups=COHORTS, modes=GENERATORS,
                draws=[*_batch(dev, "dev"), *_batch(holdout, "holdout")], controls=list(_controls(controls)))


def page(data, out):
    out = Path(out)
    require(not out.exists() and not out.is_symlink(), "输出已存在，请选择新文件")
    template = (HERE / "fault_review.html").read_text("utf8")
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8", newline="\n") as file:
        file.write(template.replace("__FAULT_DATA__", payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="核对机械故障、采样记录和人工单故障对照")
    parser.add_argument("--dev", type=Path, help="开发组三方式配对 results.json")
    parser.add_argument("--holdout", type=Path, help="新描述组三方式配对 results.json")
    parser.add_argument("--controls", type=Path, nargs=4, help="按偏移 0 到 3 排列的四份单故障 results.json")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    defaults = examples()
    data = compare(read(args.dev) if args.dev else defaults[0],
                   read(args.holdout) if args.holdout else defaults[1],
                   [read(f) for f in args.controls] if args.controls else defaults[2])
    page(data, args.out)
    print(args.out, f"生成 {len(data['draws'])} 次，对照 {len(data['controls'])} 次")
