"""Rebuild selected cars from saved neural continuations and get fresh reports."""

import argparse
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import sys
from uuid import uuid4

from decision.contract import read, require

# A draw number is unique only within the cohort. Never pick a different slot on failure.
CASES = {
    "35": ("holdout", "白色警车"),
    "01": ("dev", "蓝色白顶小车"),
    "18": ("dev", "橙色短轴赛车"),
    "37": ("dev", "橙色长轴赛车"),
}


def filename(key):
    return ("新描述" if CASES[key][0] == "holdout" else "") + f"预装续写-{key}.ldr"


def restore(key):
    """Use the original fixed parts and exact model output. A changed assembly is a failure."""
    from experiments.fresh_vehicles import BATCH, read_draws
    from experiments.vehicle_cohorts import cohort
    from generators.guided import prepare
    from generators.hybrid import assemble

    require(key in CASES, "未知的演示编号")
    group, title = CASES[key]
    name = "vehicle-holdout.example.json" if group == "holdout" else "vehicle-visuals.example.json"
    reference = read(Path(__file__).with_name(name))
    batch = cohort(group)
    path = batch.archive("guided")
    require(sha256(path.read_bytes()).hexdigest() == reference["manifests"]["guided"]["archive_sha256"],
            "续写归档已经变化")
    index = int(key) - 1
    raw = read_draws(path, guided=True, cohort=group)[index]
    prompt = batch.draws[index // BATCH][1]
    saved = reference["pairs"][index]["guided"]
    require(saved["id"] == key and prompt == saved["prompt"]
            and all(raw[k] == saved[k] for k in ("seed", "slot", "tokens")), "原始输入与样本编号不匹配")
    result = assemble(prepare(prompt, raw["seed"]), raw)
    text = result.get("ldr")
    require(text and sha256(text.encode("utf8")).hexdigest() == saved["source_sha256"] == saved["final_sha256"],
            f"{key} 号装配未能原样还原，请检查版本与网格")
    require(all(result["design"][k] == saved[k] for k in ("fixed", "proposed", "attached", "wheelbase_ldu")),
            "装入的零件与原始记录不一致")
    label = "新描述组" if group == "holdout" else "开发组"
    return dict(ldr=text, prompt=prompt, seed=raw["seed"], design=result["design"], body=result["body"],
                archive=f"{label} {key} 号 · 种子 {raw['seed']} · 批内第 {raw['slot'] + 1} 个",
                title=title, filename=filename(key))


def main(argv=None):
    from pipeline import cli

    parser = argparse.ArgumentParser(description="从已保存的续写序列还原精选小车，重新检查，不调用语言模型")
    parser.add_argument("--out", type=Path, help="新的输出目录，默认按时间命名")
    parser.add_argument("--case", choices=CASES, help="仅复验指定编号，默认全部复验")
    parser.add_argument("--no-visual", action="store_true", help="只做 13 项机械检查")
    parser.add_argument("--render-device", choices=("cpu", "gpu"), help="需要独立 Blender 环境")
    parser.add_argument("--open", action="store_true", help="完成后用浏览器打开总览")
    args = parser.parse_args(argv)
    root = args.out or Path("output") / ("selected-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    try:
        require(not root.exists() and not root.is_symlink(), "输出目录已存在，请换用新目录")
        items = {k: restore(k) for k in ([args.case] if args.case else CASES)}
        root.mkdir(parents=True)
        (root / "originals").mkdir()
        success = True
        for key, item in items.items():
            print(item["archive"], item["title"], flush=True)
            original = root / "originals" / item["filename"]
            with original.open("xb") as f:
                f.write(item["ldr"].encode("utf8"))
            folder = root / key
            spec = ["run", str(original), "--prompt", item["prompt"], "--out", str(folder)]
            if args.no_visual:
                spec.append("--no-visual")
            if args.render_device:
                spec.extend(["--render", "--render-device", args.render_device])
            code = cli.main(spec)
            data = read(folder / "decision.json") if (folder / "decision.json").is_file() else {}
            passed = code == 0 and data.get("status") == "DELIVERED"
            if passed:
                require((folder / "accepted/C01-v1.ldr").read_bytes() == item["ldr"].encode("utf8"),
                        "复验交付文件已变化，请核查任务记录")
                checks = data["accepted"][0]["preferences"]
                details = data.get("requested_details", {}).get("C01", [])
                evidence = "齐全" if details and all(v["matched"] for v in details) else "待确认"
                print(f"{key} 号　必检 13/13　主色 {checks.get('body_color', '未评估')}　"
                      f"图文 {checks.get('appearance', '未评估')}　指定部件证据{evidence}", flush=True)
            if args.render_device:
                passed = passed and bool(data.get("display")) and all(
                    r["status"] == "READY" for r in data["display"]
                )
            if not passed:
                success = False
                print(key, "复验或渲染未完成，请查看对应报告。", file=sys.stderr)
        code = cli.main(["gallery", str(root)])
        if not code and args.open:
            import webbrowser
            webbrowser.open((root / "index.html").resolve().as_uri())
        return code or (0 if success else 2)
    except (ImportError, ValueError, OSError, KeyError, TypeError, RuntimeError, IndexError) as exc:
        print(f"未完成原样复验。{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
