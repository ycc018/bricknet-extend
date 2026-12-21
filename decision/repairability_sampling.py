"""小样本机制检查。比较自由续写与指定下一步后续写。仅 generate 需要本地权重和 CUDA。"""
import argparse
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter

import bricknet as bn

from . import mechanical_probes as mp
from .first_action import check_action, load_example

SEEDS = tuple(range(41001, 41007))
CAP = 640
PARAMS = dict(temperature=.8, top_k=20, top_p=.95)


def arms():
    truck, kart = mp.examples()
    items = []
    for tag, case, tree, keep, changed in (
        ("T6", "n09-12203-0", truck, 6, mp.stud_move(truck, 6, (0, 0, 0))),
        ("K12", "n10-12101-0", kart, 12, mp.retyre(kart, {12: "50951"})),
        ("K5", "n10-12101-0", kart, 5, mp.stud_move(kart, 5, (0, 3, 90))),
    ):
        text = bn.serialize_tree(tree)
        example = load_example(case)[0]
        digest = sha256(text.encode()).hexdigest()
        if digest != example["original_sha256"]:
            raise ValueError("示例原车与提示不符")
        cut = 2*keep-1
        prefix = "".join(text.splitlines(keepends=True)[:cut])
        changed_lines = bn.serialize_tree(changed).splitlines(keepends=True)
        step = "".join(changed_lines[cut:cut+2])
        if "".join(changed_lines[:cut]) != prefix or check_action(text, keep, step).state != "clear":
            raise ValueError("手动首件必须能装入当前前缀")
        for kind, added in (("free", ""), ("fixed", step)):
            items.append(dict(name=tag+"-"+kind, case=case, keep=keep, forced=added,
                              base=example["caption"]+"\n"+prefix, original_sha256=digest,
                              state="clear" if added else "free"))
    return items


def batch(items, seed):
    j = SEEDS.index(seed)
    return (items[j:]+items[:j])*4


def trim(ids, stops, cap, paid):
    if not 0 <= paid < cap:
        raise ValueError("手动动作超出预算")
    allowed = cap-paid
    for i, token in enumerate(ids[:allowed]):
        if token in stops:
            return ids[:i+1], False
    if len(ids) < allowed:
        raise ValueError("未终止且输出长度不足")
    return ids[:allowed], True


def path_mass(rows, tokens):
    """只评估给定编码序列，首个被截断采样器排除的 token 从 0 编号。"""
    if len(rows) != len(tokens):
        raise ValueError("动作长度不匹配")
    mass = 1.
    for i, (row, tok) in enumerate(zip(rows, tokens)):
        prob = dict(row).get(tok, 0.)
        if not prob:
            return 0., i
        mass *= prob
    return mass, None


def _network(root=None):
    import torch
    import peft
    from transformers import AutoModelForCausalLM, AutoTokenizer

    root = Path(root if root is not None else os.environ["BRICKNET_DATA"])
    base = root / "Qwen3-0.6B"
    tok = AutoTokenizer.from_pretrained(base, padding_side="left", local_files_only=True)
    tok.pad_token = tok.eos_token
    torch.backends.cuda.matmul.allow_tf32 = True
    net = AutoModelForCausalLM.from_pretrained(base, device_map={"": 0}, dtype="bfloat16",
                                               local_files_only=True)
    for kind in ("PT", "SFT"):
        net = peft.PeftModel.from_pretrained(net, root / ("BrickNet-0.6B-"+kind),
                                            local_files_only=True).merge_and_unload()
    net.eval()
    net.generation_config.pad_token_id = tok.pad_token_id
    return net, tok


def _ids(tok, s):
    if not s:
        return []
    ids = tok.encode(s[:-1], add_special_tokens=False) + tok.encode("\n", add_special_tokens=False)
    if tok.decode(ids, skip_special_tokens=True) != s:
        raise ValueError("分词与文本不符")
    return ids


def _score(net, tok, item):
    import torch
    from .first_action_model import _choices

    prefix, forced = _ids(tok, item["base"]), _ids(tok, item["forced"])
    ids = torch.tensor([prefix+forced[:-1]], device=net.device)
    with torch.inference_mode():
        out = net(ids, logits_to_keep=len(forced))
        rows = _choices(out.logits[0])
    mass, first_zero = path_mass(rows, forced)
    return dict(name=item["name"], mass=mass, first_zero=first_zero, ids=forced,
                probabilities=[dict(row).get(i, 0.) for row, i in zip(rows, forced, strict=True)])


def _draw(net, tok, items, seed):
    import torch

    end = net.generation_config.eos_token_id
    stops = set(end if isinstance(end, (list, tuple)) else [end])
    added = [_ids(tok, x["forced"]) for x in items]
    inputs = [_ids(tok, x["base"])+a for x, a in zip(items, added, strict=True)]
    if any(stops.intersection(a) for a in inputs):
        raise ValueError("前缀含终止符")
    length = max(map(len, inputs))
    pad = tok.pad_token_id
    ids = torch.tensor([[pad]*(length-len(a))+a for a in inputs], device=net.device)
    mask = ids.ne(pad).long()
    torch.manual_seed(seed)
    with torch.inference_mode():
        output = net.generate(ids, attention_mask=mask, cache_implementation="static",
                              disable_compile=True, do_sample=True, max_new_tokens=CAP, **PARAMS)
    results = []
    for j, data in enumerate(output[:, length:].tolist()):
        paid = len(added[j])
        seq, truncated = trim(data, stops, CAP, paid)
        results.append(dict(**items[j], seed=seed, slot=j, cap=CAP, params=PARAMS, paid=paid,
                            tokens=paid+len(seq), truncated=truncated,
                            continuation=tok.decode(seq, skip_special_tokens=True)))
    return results


def _store(file, data):
    tmp = file.with_suffix(".partial")
    tmp.write_text("".join(json.dumps(row, ensure_ascii=False, allow_nan=False)+"\n" for row in data),
                   encoding="utf-8")
    tmp.replace(file)


def read(file):
    return list(map(json.loads, file.read_text(encoding="utf-8").splitlines()))


def validate(rows, items, seed):
    for i, (row, item) in enumerate(zip(rows, items, strict=True)):
        fields = dict(**item, seed=seed, slot=i, cap=CAP, params=PARAMS)
        if (any(row.get(k) != v for k, v in fields.items())
                or type(row["paid"]) is not int or type(row["tokens"]) is not int
                or type(row["truncated"]) is not bool or not 0 <= row["paid"] < row["tokens"] <= CAP
                or bool(row["paid"]) != bool(item["forced"])
                or (row["truncated"] and row["tokens"] != CAP)
                or not isinstance(row["continuation"], str)):
            raise ValueError("批次与指定实验不一致")


def generate(folder):
    items = arms()
    folder.mkdir(parents=True, exist_ok=True)
    net, tok = _network()
    scores = [_score(net, tok, x) for x in items if x["forced"]]
    print([(s["name"], s["mass"], s["first_zero"]) for s in scores], flush=True)
    ledger = folder/"paths.jsonl"
    if ledger.exists() and read(ledger) != scores:
        raise ValueError("首件打分与已存实验不同，请用新目录")
    if not ledger.exists():
        _store(ledger, scores)
    for seed in SEEDS:
        file = folder / f"seed-{seed}.jsonl"
        group = batch(items, seed)
        if file.exists():
            validate(read(file), group, seed)
            continue
        t = perf_counter()
        rows = _draw(net, tok, group, seed)
        validate(rows, group, seed)
        _store(file, rows)
        print(seed, len(rows), round(perf_counter()-t, 2), "s", flush=True)


@lru_cache(maxsize=4)
def _original(case):
    tree = dict(zip(("n09-12203-0", "n10-12101-0"), mp.examples(), strict=True))[case]
    text = bn.serialize_tree(tree)
    return tree, text, mp.analyze(text, [])["checks"]


@lru_cache(maxsize=1024)
def _first(text, k, first):
    return check_action(text, k, first).state


@lru_cache(maxsize=256)
def _full(text, case, k):
    original, _, before = _original(case)
    parsed = bn.parse_sample(text)
    if parsed.error:
        return dict(reason="parse")
    tree = parsed.tree
    if mp.common_prefix(original, tree) < k:
        raise ValueError("保留部分改变")
    ldr = bn.graph_to_ldr(bn.tree_to_graph(tree))
    # 去掉颜色和顺序，仅用零件型号和位姿去重，坐标系沿用原车。
    body = sorted(" ".join(x.split()[2:]) for x in ldr.splitlines())
    shape = sha256("\n".join(body).encode()).hexdigest()
    report = mp.analyze(text, [])
    passed = not report["missing_meshes"] and mp.screen(before, report)
    cat = bn.load_catalog()
    names = [cat.id_to_name[p.part_id] for p in tree.parts]
    tyres = [cat.id_to_stem[p.part_id] for p, name in zip(tree.parts, names) if name.startswith("tyre ")]
    reason = ("mesh" if report["missing_meshes"] else "pass" if passed else
              "collision" if report["faults"] else "wheels" if len(report["wheels"]) != 4
              or report["unresolved"] else "other")
    return dict(parsed=1, shape=shape, hit=int(passed), reason=reason,
                first_conflict=min((max(f["parts"]) for f in report["faults"]), default=None),
                guard_6_hit=int(len(names) > 6 and "mudguard" in names[6] and
                                any(6 in f["parts"] for f in report["faults"])),
                guards=sum("mudguard" in n for n in names), tyres=",".join(tyres),
                sets=len(report["wheels"]), mechanism=report["mechanism"],
                rotation=report["rotation_pass"], faults=len(report["faults"]))


def evaluate(row):
    k = row["keep"]
    _, original, _ = _original(row["case"])
    prefix = "".join(original.splitlines(keepends=True)[:2*k-1])
    suffix = row["forced"]+row["continuation"]
    first = "".join(suffix.splitlines(keepends=True)[:2])
    state = _first(original, k, first) if len(first.splitlines()) == 2 else "unknown"
    result = {key: row[key] for key in ("name", "seed", "slot", "tokens", "paid")}
    result.update(clear=int(state == "clear"), first=state, parsed=0, hit=0, reason="truncated",
                  shape="", guards=None, tyres="", sets=None, mechanism="", rotation=None, faults=None,
                  first_conflict=None, guard_6_hit=None)
    if not row["truncated"]:
        result.update(_full(prefix+suffix, row["case"], k))
    return result


def summarize(rows):
    data = []
    for name in dict.fromkeys(row["name"] for row in rows):
        selected = [r for r in rows if r["name"] == name]
        passes = [r for r in selected if r["hit"]]
        data.append(dict(name=name, n=len(selected), clear=sum(r["clear"] for r in selected),
                         parsed=sum(r["parsed"] for r in selected), hits=len(passes),
                         unique_pass=len({r["shape"] for r in passes}),
                         truncated=sum(r["reason"] == "truncated" for r in selected),
                         hit_unknown=sum(r["mechanism"] == "UNKNOWN" for r in passes),
                         hit_with_guard=sum(r["guards"] > 0 for r in passes),
                         batches_with_hit=len({r["seed"] for r in passes})))
    return data


def archived():
    """用冻结的原车前缀和生成文本还原批次，不需要模型和 CUDA。"""
    path = Path(__file__).with_name("repairability.samples.jsonl")
    saved = read(path)
    items = arms()
    records = []
    if len(saved) != len(items)*4*len(SEEDS):
        raise ValueError("样本数与固定实验不一致")
    for n, seed in enumerate(SEEDS):
        group = batch(items, seed)
        start = n*len(group)
        raw = [dict(x, cap=CAP, params=PARAMS, **s)
               for x, s in zip(group, saved[start:start+len(group)], strict=True)]
        validate(raw, group, seed)
        records.extend(raw)
    return records


def tail_check(row):
    """对原 K12 指定首件组追加复验。三个受控端点单独记账。"""
    if row["name"] != "K12-fixed" or row["truncated"]:
        raise ValueError("仅适用卡丁车指定首胎的原始完整样本")
    case = row["case"]
    _, original, _ = _original(case)
    lines = original.splitlines(keepends=True)
    partial = "".join(lines[:23])+row["forced"]
    seq = (partial+row["continuation"]).splitlines(keepends=True)
    if len(seq) < 29:
        raise ValueError("第四轮动作不完整")
    stop = "".join(seq[:29])
    versions = {"only_12": partial+"".join(lines[25:]), "stop_15": stop,
                "seat": stop+"".join(lines[29:])}
    result = dict(seed=row["seed"], slot=row["slot"])
    for key, v in versions.items():
        check = _full(v, case, 12)
        result[key] = check.get("hit", 0)
        result[key+"_shape"] = check.get("shape", "")
    return result


def review(folder, replay=False):
    from .repairability_study import write_rows

    items = arms()
    saved = archived() if replay else []
    folder.mkdir(parents=True, exist_ok=True)
    data, tails = [], []
    for seed in SEEDS:
        group = batch(items, seed)
        raw = ([r for r in saved if r["seed"] == seed] if replay
               else read(folder/f"seed-{seed}.jsonl"))
        validate(raw, group, seed)
        for record in raw:
            data.append(evaluate(record))
            if replay and record["name"] == "K12-fixed":
                tails.append(tail_check(record))
        print(seed, "reviewed", len(data), flush=True)
    write_rows(folder/"observations.csv", data)
    stats = summarize(data)
    write_rows(folder/"summary.csv", stats)
    for row in stats:
        print(row)
    if tails:
        write_rows(folder/"tail.csv", tails)
        for key in ("only_12", "stop_15", "seat"):
            print(key, sum(r[key] for r in tails), "/", len(tails),
                  "unique", len({r[key+"_shape"] for r in tails}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="复验目录中已生成的原始数据")
    mode.add_argument("--replay", action="store_true", help="复验仓库归档的 144 条续写")
    args = parser.parse_args()
    if args.review or args.replay:
        review(args.folder, args.replay)
    else:
        generate(args.folder)
