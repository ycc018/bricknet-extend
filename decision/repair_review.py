"""离线四轮车规则试装。缺省仅列建议，指定每种修法的预算后在副本上搜索并复验。"""
import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import bricknet as bn
from verifier import verify

from .mechanical_features import wheel_sets
from .repair_rules import diagnose
from .repairability import RepairStudy
from .rollback import static_plan


@dataclass(frozen=True)
class Rule:
    name: str
    role: str
    edit: str
    hypothesis: str


# 规则只提出试验。零件型号、朝向及能否通过均由搜索与验证给出。
RULES = (
    Rule("REPLACE_TYRE", "tyre", "tyre", "保留最长无静态冲突前缀，试同接口的其他轮胎"),
    Rule("MOVE_SUPPORT", "support", "stud", "移动轮组的直接支承件，试能否避开干涉"),
    Rule("MOVE_GUARD", "guard", "stud", "保留挡泥板，试其他安装位置"),
    Rule("REMOVE_GUARD", "guard", "delete", "只试明确允许移除的末端挡泥板"),
)


def _proposals(study, plan, before, report, protected, removable, replace_tyres):
    catalog = bn.load_catalog()
    names = [catalog.id_to_name[p.part_id] for p in study.tree.parts]
    wheels, pending = wheel_sets(names, report["connections"])
    if len(wheels) != 4 or pending:
        return [], ["WHEEL_MAPPING"]
    contacts = [f for f in before["findings"] if f["code"] == "STATIC_COLLISION"]
    tyres = {t for f in contacts for t in f["tyres"]}
    guards = {g for f in contacts for g in f["guards"]}
    supports = {s for _, t, s in wheels if t in tyres and s is not None}
    roles = dict(tyre=tyres, support=supports, guard=guards)
    capable = dict(tyre=set(study.tyres) if replace_tyres else set(), stud=study.studs,
                   delete=removable)
    proposals, excluded = [], []
    for rule in RULES:
        subjects = roles[rule.role]
        if not subjects:
            continue
        edits = subjects & capable[rule.edit]
        if rule.edit == "tyre":
            edits = {i for i in edits if i >= plan.max_keep}
        edits = {i for i in edits if study.desc[i].isdisjoint(protected)}
        if not edits:
            excluded.append(rule.name + ":NO_ALLOWED_EDIT")
            continue
        # 同一棵刚性移位的子树内两件的相对位置不变。只检验能触及每对冲突的单类方案。
        uncovered = [(a, b) for a, b in plan.pairs
                     if not any((a in study.desc[i]) != (b in study.desc[i]) for i in edits)]
        if uncovered:
            excluded.append(rule.name + ":INCOMPLETE_COVERAGE")
            continue
        keep = plan.max_keep if rule.edit == "tyre" else min(edits)
        proposals.append(dict(rule=rule.name, edit=rule.edit, hypothesis=rule.hypothesis,
                              keep=keep, allowed=sorted(edits), pairs=[list(p) for p in plan.pairs]))
    return proposals, excluded


def review(text, *, budget=None, replace_tyres=True, protected=(), removable=(), min_studs=False):
    """对一条生成序列重新验证。budget 为每类最多试装的非空方案数，None 只提议。"""
    if (budget is not None and (type(budget) is not int or budget < 0)
            or type(replace_tyres) is not bool or type(min_studs) is not bool):
        raise ValueError("预算或开关无效")
    study = RepairStudy(text)
    protected, removable = tuple(protected), tuple(removable)
    if any(type(i) is not int or not 0 <= i < study.n for i in protected + removable):
        raise ValueError("受保护或可移除实例编号无效")
    protected, removable = set(protected), set(removable)
    report = verify(study.ldr, required_wheels=4)
    before = diagnose(report)
    guards = {i for f in before["findings"] for i in f.get("guards", [])}
    if protected & removable or not removable <= (guards & study.leaves) - study.wheel_parts:
        raise ValueError("只可授权移除本次冲突中未受保护的末端挡泥板")
    result = dict(before=before, probes=[], excluded=[], next="NO_REPAIR",
                  policy=dict(protected=sorted(protected), removable=sorted(removable),
                              replace_tyres=replace_tyres, min_studs=min_studs, per_rule_budget=budget))
    checks = report["checks"]
    if before["status"] != "FAIL":
        return dict(result, next="NEED_EVIDENCE" if before["status"] == "UNKNOWN" else "NO_REPAIR")
    if checks["parse"]["status"] != "PASS" or checks["static_collision"]["missing_meshes"]:
        return dict(result, next="NEED_EVIDENCE")
    if (checks["static_collision"]["status"] != "FAIL" or
            any(checks[k]["status"] != "PASS" for k in ("connectivity", "duplicates", "wheel_count"))):
        return dict(result, next="DIAGNOSIS_ONLY")
    plan = static_plan(study.text, study.ldr, report)
    proposals, excluded = _proposals(study, plan, before, report, protected, removable, replace_tyres)
    result.update(probes=proposals, excluded=excluded)
    if not proposals:
        return dict(result, next="NEED_EVIDENCE" if "WHEEL_MAPPING" in excluded else "EXPAND_SCOPE")
    if budget is None:
        return dict(result, next="PROBES_READY")
    for p in proposals:
        trial = study.solve(p["keep"], moves=p["edit"] == "stud", tyres=p["edit"] == "tyre",
                            delete=p["allowed"] if p["edit"] == "delete" else (),
                            allowed=p["allowed"], min_studs=min_studs, budget=budget, max_edits=2)
        p["search"] = trial.summary()
        if trial.witness:
            if not protected.isdisjoint(trial.witness.touched):
                raise ValueError("副本改变了受保护零件")
            fresh = bn.parse_sample(trial.witness.text)
            if fresh.error:
                raise ValueError("试装序列无法重新解析")
            ldr = bn.graph_to_ldr(bn.tree_to_graph(fresh.tree))
            p["after"] = diagnose(verify(ldr, required_wheels=4))
            if p["after"]["status"] == "FAIL":
                raise ValueError("试装与独立复验不一致")
    if any("after" in p for p in proposals):
        return dict(result, next="COMPARE_WITNESSES")
    if any(p["search"]["reason"] == "budget" for p in proposals):
        return dict(result, next="BUDGET_LIMIT")
    if any(p["search"]["status"] == "unknown" for p in proposals):
        return dict(result, next="NEED_EVIDENCE")
    return dict(result, next="EXPAND_SCOPE")


def read_preference(result, message):
    """可选的语义建议接口，只读未试装清单中的非删除方案名。无网络调用或执行权。"""
    if (result["next"] != "PROBES_READY" or not isinstance(message, dict)
            or set(message) != {"prefer"} or not isinstance(message["prefer"], str)):
        return None
    for p in result["probes"]:
        if p["edit"] != "delete" and p["rule"] == message["prefer"]:
            return p["rule"]
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="四轮车 .path 或只做诊断的 .ldr")
    parser.add_argument("--budget", type=int, help="每类试装预算，省略时只列清单")
    parser.add_argument("--protect", type=int, nargs="+", default=[])
    parser.add_argument("--removable", type=int, nargs="+", default=[])
    parser.add_argument("--keep-tyres", action="store_true")
    parser.add_argument("--min-studs", action="store_true")
    a = parser.parse_args(argv)
    text = a.model.read_text(encoding="utf-8-sig")
    if a.model.suffix.lower() == ".ldr":
        if a.budget is not None or a.protect or a.removable or a.keep_tyres or a.min_studs:
            parser.error("LDraw 仅支持诊断，试装需原生成序列")
        data = diagnose(verify(text))
    elif a.model.suffix.lower() == ".path":
        if text and not text.endswith("\n"):
            text += "\n"
        data = review(text, budget=a.budget, replace_tyres=not a.keep_tyres,
                      protected=a.protect, removable=a.removable, min_studs=a.min_studs)
    else:
        parser.error("仅支持 .path 和 .ldr 文件")
    print(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
