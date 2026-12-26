"""Compare frozen vehicle runs without feeding their visual results back to the decision loop."""

import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path

from decision.contract import REQUIRED, read, require
from pipeline.files import _json, _write, load
from requirements_parser import preferences
from requirements_parser.details import inspect_details
from .fresh_vehicles import BATCH, BODY_CAP, FULL_CAP, PARAMS, REFERENCE_FILES, read_draws
from .vehicle_cohorts import cohort
from .vehicle_study import summarize

MODES = ("bricknet", "hybrid", "guided")


def eligible(row):
    return row.get("status") == "DELIVERED" and row.get("final_checks") == len(REQUIRED)


def index(doc, mode):
    """Check the actual draw of every attempt, even if it never produced an LDraw."""
    require(mode in MODES, "生成方式未知")
    hybrid = mode == "hybrid"
    guided = mode == "guided"
    m = doc["manifest"]
    name = m.get("cohort", "dev")
    batch = cohort(name)
    archive = batch.archive(mode)
    require(
        m["generator"] == mode
        and m["archive_sha256"] == sha256(archive.read_bytes()).hexdigest()
        and m["weights"] == REFERENCE_FILES
        and m["params"] == PARAMS
        and m["prompts"] == list(batch.prompts)
        and m["seeds"] == [s for s, _ in batch.draws]
        and m["batch_size"] == BATCH
        and m["cap"] == (BODY_CAP if hybrid or guided else FULL_CAP),
        "请使用同一套固定原始采样归档与配置",
    )
    draws = read_draws(archive, hybrid=hybrid, guided=guided, cohort=name)
    keys = [f"{i:02}" for i in range(1, len(draws) + 1)]
    all_rows = doc["cases"] + doc["skipped"]
    require(
        len(all_rows) == m["generated"] == len(draws) and sorted(x["id"] for x in all_rows) == keys,
        "重复、缺失或错误的样本编号",
    )
    rows = {r["id"]: r for r in all_rows}
    require(all("error" in r and "status" not in r for r in doc["skipped"]), "未装配样本的状态无效")
    for r in doc["cases"]:
        require(
            "error" not in r
            and r["status"] in ("DELIVERED", "STOPPED")
            and type(r["version"]) is int
            and r["version"] >= 1
            and (r["status"] == "DELIVERED")
            == (r["final_checks"] == len(REQUIRED))
            == (r["final"] == "ELIGIBLE"),
            "机械验收结论不一致",
        )
    for i, (key, raw) in enumerate(zip(keys, draws, strict=True)):
        r = rows[key]
        require(
            r["prompt"] == batch.draws[i // BATCH][1]
            and all(r[k] == raw[k] for k in ("seed", "slot", "tokens")),
            "样本与原始生成输入不一致",
        )
    require(
        sum(r["tokens"] for r in all_rows) == m["new_tokens"]
        and all(doc["summary"].get(k) == v for k, v in summarize(doc["cases"]).items()),
        "统计结果与逐车记录不符",
    )
    return {key: rows[key] for key in keys}


def model(base, row):
    folder = base / row["id"]
    path = folder / "C01" / f"v{row['version']}" / "model.ldr"
    require(
        path.resolve().is_relative_to(base.resolve())
        and path.is_file()
        and sha256(path.read_bytes()).hexdigest() == row["final_sha256"],
        "最终模型缺失或摘要不一致",
    )
    engine = load(folder)
    v = engine.pool.current("C01")
    require(
        engine.pool.state["prompt"] == row["prompt"]
        and engine.state["status"] == row["status"]
        and v["version"] == row["version"]
        and v["sha256"] == row["final_sha256"]
        and v["classification"]["outcome"] == row["final"]
        and sum(x["check"] in REQUIRED and x["status"] == "PASS" for x in v["report"]["results"])
        == row["final_checks"],
        "车身、提示词或机械报告与原实验不一致",
    )
    return v["ldr"]


def evaluate(text, prompt, folder):
    from verifier import verify
    from verifier.views import VIEWS

    scope = preferences(prompt)
    scope["appearance"]["description"] = prompt
    require("body_color" in scope, "本次配对实验要求原始提示词有明确车身颜色")
    checks = verify(text, required_wheels=4, visual=scope, views_dir=folder)["checks"]
    result = {}
    for key, fields in (
        ("appearance", ("score", "min_view_score", "min_score", "model")),
        ("body_color", ("expected", "expected_share", "observed")),
    ):
        item = checks[key]
        summary = (item.get("evidence") or [{}])[0]
        result[key] = {k: item[k] for k in ("status", "code", "reason")} | {
            k: summary[k] for k in fields if k in summary
        }
    views = []
    for detail in checks["appearance"].get("evidence", [])[1:]:
        v = detail["view"]
        require(v in VIEWS and (folder / (v + ".png")).is_file(), "验证器视图不完整")
        views.append(
            dict(
                view=v,
                score=detail.get("score"),
                sha256=sha256((folder / (v + ".png")).read_bytes()).hexdigest(),
            )
        )
    result["views"] = views
    return result


def stats(rows):
    valid = [x for x in rows if eligible(x)]
    requested = [x for x in valid if x.get("details")]

    def passed(x, k):
        return x.get(k, {}).get("status") == "PASS"

    return dict(
        attempts=len(rows),
        assembled=sum("error" not in x for x in rows),
        first=sum(x.get("original_checks") == len(REQUIRED) for x in rows),
        mechanical=len(valid),
        tokens=sum(x["tokens"] for x in rows),
        color=sum(passed(x, "body_color") for x in valid),
        appearance=sum(passed(x, "appearance") for x in valid),
        both=sum(passed(x, "appearance") and passed(x, "body_color") for x in valid),
        requested=len(requested),
        matched=sum(all(d["matched"] for d in x["details"]) for x in requested),
        complete=sum(
            passed(x, "appearance") and passed(x, "body_color") and all(d["matched"] for d in x["details"])
            for x in requested
        ),
    )


def downloads(data, models):
    """Embed only verified final versions and leave failed assemblies out of the shareable page."""
    result = {}
    for p in data["pairs"]:
        for mode in data["manifests"]:
            row = p[mode]
            if not eligible(row):
                continue
            text = models[mode, p["id"]].encode("utf8")
            digest = sha256(text).hexdigest()
            require(digest == row["final_sha256"], "合格装配内容与复验记录不一致")
            result[digest] = base64.b64encode(text).decode("ascii")
    return result


def page(data, out, *, models=None):
    images = {}
    for p in data["pairs"]:
        for mode in data["manifests"]:
            for view in p[mode].get("views", []):
                raw = (out / mode / p["id"] / (view["view"] + ".png")).read_bytes()
                require(sha256(raw).hexdigest() == view["sha256"], "视图内容已改变")
                images[view["sha256"]] = base64.b64encode(raw).decode("ascii")
    files = downloads(data, models) if models is not None else {}
    labels = cohort(data["manifests"]["bricknet"].get("cohort", "dev")).labels
    payload = json.dumps(
        dict(**data, images=images, files=files, labels=labels), ensure_ascii=False, allow_nan=False
    ).replace("<", r"\u003c")
    template = Path(__file__).with_name("visuals.html").read_text("utf8")
    _write(out / "index.html", template.replace("__VEHICLE_DATA__", payload))


def run(free, hybrid, out, *, guided=None):
    bases = {"bricknet": Path(free), "hybrid": Path(hybrid)}
    if guided:
        bases["guided"] = Path(guided)
    out = Path(out)
    require(not out.exists(), "请为对照页指定新的输出目录")
    docs = {m: read(path / "results.json") for m, path in bases.items()}
    manifests = {m: doc["manifest"] for m, doc in docs.items()}
    for m, path in bases.items():
        require(read(path / "study.json") == manifests[m], "实验清单不一致")
    require(
        len({m.get("cohort", "dev") for m in manifests.values()}) == 1
        and all(
            all(manifests["bricknet"][k] == m[k] for m in manifests.values())
            for k in ("version", "code", "evaluation", "trials", "weights", "params", "prompts", "seeds")
        ),
        "各批次使用的版本或设置不同，请用同一版本重新回放",
    )
    indexed = {m: index(doc, m) for m, doc in docs.items()}
    models = {
        (m, k): model(bases[m], r) for m, rows in indexed.items() for k, r in rows.items() if "error" not in r
    }
    out.mkdir(parents=True)
    pairs = []
    for key, source in indexed["bricknet"].items():
        pair = {k: source[k] for k in ("id", "prompt", "seed", "slot")}
        for m in bases:
            r = indexed[m][key]
            if eligible(r):
                r["details"] = inspect_details(r["prompt"], models[m, key])
                r.update(evaluate(models[m, key], r["prompt"], out / m / key))
                print(key, m, r["body_color"]["status"], r["appearance"]["status"], flush=True)
            pair[m] = r
        pairs.append(pair)
    data = dict(
        manifests=manifests,
        summary={m: stats(list(rows.values())) for m, rows in indexed.items()},
        pairs=pairs,
    )
    _json(out / "results.json", data)
    page(data, out, models=models)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="比较固定采样的机械通过与四视角外观结果")
    parser.add_argument("--guided", type=Path, help="可选，加入预装部件的独立批次")
    for name in ("free", "hybrid", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(run(**vars(parser.parse_args()))["summary"])
