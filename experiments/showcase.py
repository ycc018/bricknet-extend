"""Build seven demonstration tasks, or ten with the optional neural comparisons."""

import argparse
from pathlib import Path
import sys

from pipeline import cli

PROMPTS = {
    "car": "A small red car with a front hood, a clear windshield, a cab and a roof. It has four black wheels on two parallel axles, two in front and two in the rear.",
    "kart": "A small blue go-kart with a steering wheel and four rubber tires.",
    "police": "A white police car with a red and blue light bar and four black wheels.",
    "pickup": "A yellow pickup truck with a windshield, an open cargo bed and four black tires.",
    "sport": "A small orange sports car with a black rear spoiler and four black wheels.",
}
BLUE = "A small blue car with an open cockpit, one seat, a steering wheel and exposed studs on the hood. It has four black wheels on two parallel axles."
MODELS = Path(__file__).resolve().parents[1] / "tests" / "models"


def commands(root, *, neural, visual, render, extended=False):
    if extended and not neural:
        raise ValueError("完整演示需要显式启用 --neural")
    cases = []

    def add(name, prompt, *source, repair=False):
        spec = ["run", *source, "--prompt", prompt, "--out", str(root / name)]
        if repair:
            spec.extend(["--mechanical", "--compare"])
            if visual:
                spec.append("--paint")
        if not visual:
            spec.append("--no-visual")
        if render:
            spec.extend(["--render", "--render-device", render])
        cases.append(spec)

    if neural:
        add(
            "bricknet",
            BLUE,
            "--generator",
            "bricknet",
            "--seed",
            "823997933",
            "--count",
            "1",
            "--seconds",
            "1200",
            repair=True,
        )
    else:
        add("blue-repair", BLUE, str(MODELS / "blue-tilted.ldr"), repair=True)
    for name, prompt in PROMPTS.items():
        add(name, prompt, "--generator", "builder", "--count", "2", "--seed", "7202")
    add("kart-repair", PROMPTS["kart"], str(MODELS / "n10-12101-0.path"), repair=True)
    if extended:
        kart = "A red two-seat go-kart with a steering wheel and four rubber tires."
        add("two-seats", kart, "--generator", "builder", "--count", "2", "--seed", "7202", "--target", "2")
        for mode, text, seed in (("hybrid", PROMPTS["sport"], "971031"), ("guided", kart, "971003")):
            add(
                mode,
                text,
                "--generator",
                mode,
                "--seed",
                seed,
                "--count",
                "1",
                "--resamples",
                "2",
                "--seconds",
                "1300",
                repair=True,
            )
    return cases


def main(argv=None):
    from decision.contract import read

    parser = argparse.ArgumentParser(
        description="生成一组可回放示例。默认读取两辆原始车，按规则搭建另外五种车型。"
    )
    parser.add_argument("--out", type=Path, required=True, help="请提供一个尚不存在的目录")
    parser.add_argument("--neural", action="store_true", help="蓝车使用原始种子重新调用 BrickNet，需要 CUDA")
    parser.add_argument(
        "--extended", action="store_true", help="配合 --neural 增加混合生成、预装部件和双座样例"
    )
    parser.add_argument("--no-visual", action="store_true", help="只做机械复验，不改色")
    parser.add_argument("--render-device", choices=("cpu", "gpu"), help="显式启用 Blender 高清渲染")
    parser.add_argument("--zip", type=Path, help="同时创建离线演示包")
    args = parser.parse_args(argv)
    if args.extended and not args.neural:
        parser.error("--extended 需要同时指定 --neural")
    if args.out.exists() or (args.zip and (args.zip.exists() or args.zip.suffix.lower() != ".zip")):
        print("已有输出或压缩包文件名无效。请另选新位置。", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=False)
    outcomes = []
    for spec in commands(
        args.out,
        neural=args.neural,
        visual=not args.no_visual,
        render=args.render_device,
        extended=args.extended,
    ):
        folder = Path(spec[spec.index("--out") + 1])
        code = cli.main(spec)
        path = folder / "decision.json"
        data = read(path) if path.is_file() else {}
        done = data.get("status") == "DELIVERED"
        if args.render_device:
            done = (
                done
                and bool(data.get("display"))
                and all(r.get("status") == "READY" for r in data["display"])
            )
        outcomes.append((folder.name, code == 0 and done))
    code = cli.main(["gallery", str(args.out), *(["--zip", str(args.zip)] if args.zip else [])])
    for key, success in outcomes:
        print(key, "交付完成" if success else "未完成，请查看任务详情")
    return code or (0 if all(success for _, success in outcomes) else 2)


if __name__ == "__main__":
    raise SystemExit(main())
