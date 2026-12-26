"""Local preflight. Does not import the verifier or load/download model weights."""

import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def available(package):
    try:
        return find_spec(package) is not None
    except (ValueError, ImportError):
        return False


def builder_parts():
    from generators.builder import DEFAULT, NAMES, Vehicle

    return sorted(
        {
            line.split()[-1].removesuffix(".dat")
            for kind in NAMES
            for seed in (1, 2)
            for seats in ((1,2) if kind=="kart" else (1,))
            for line in Vehicle(kind, DEFAULT[kind], seed, seats=seats).build().splitlines()
        }
    )


def _file(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _cuda():
    try:
        import torch

        return torch.cuda.is_available()
    except Exception:
        return False


def root_path():
    if os.getenv("BRICKNET_DATA"):
        return Path(os.environ["BRICKNET_DATA"])
    if available("platformdirs"):
        import platformdirs

        return Path(platformdirs.user_data_dir("bricknet"))
    return ROOT / ".bricknet-data"


def check(root, *, cuda=None, renderer=None):
    parts = builder_parts()
    root = Path(root).resolve()
    weights = root / "models" if (root / "models" / "Qwen3-0.6B").is_dir() else root
    if cuda is None:
        cuda = _cuda()
    py = renderer or ROOT / ".bricknet-render-env" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    bpy = (
        (py.parent.parent / "Lib" / "site-packages" / "bpy").is_dir()
        if os.name == "nt"
        else any(py.parent.parent.glob("lib/python*/site-packages/bpy"))
    )

    def missing(names):
        return [name for name in names.split() if not available(name)]

    def files(base, names):
        return [str(name) for name in names if not _file(base / name)]

    def feature(title, problems, help_text):
        return dict(title=title, ok=not problems, missing=problems, hint=help_text)

    cvx = files(root, [f"cvx/{part}.cvx.obj" for part in parts])
    glb = files(root, [f"glb/{part}.glb" for part in parts])
    core = missing("bricknet numpy scipy platformdirs networkx yaml pybullet")
    if sys.version_info < (3, 11):
        core.append("Python 3.11+")
    view = missing("trimesh PIL numpy scipy pybullet") + glb
    neural = files(
        weights,
        [
            "Qwen3-0.6B/config.json",
            "Qwen3-0.6B/tokenizer.json",
            "Qwen3-0.6B/model.safetensors",
            *[
                f"BrickNet-0.6B-{stage}/{name}"
                for stage in ("PT", "SFT")
                for name in ("adapter_config.json", "adapter_model.safetensors")
            ],
        ],
    )
    siglip = files(
        root / "models" / "siglip2-base-patch16-224",
        [
            "config.json",
            "model.safetensors",
            "tokenizer.json",
            "preprocessor_config.json",
        ],
    )
    return dict(
        python=sys.executable,
        data=str(root),
        cuda=bool(cuda),
        parts=len(parts),
        mechanical=feature(
            "结构化生成与机械验证",
            core + cvx,
            "按 README 安装 BrickNet、networkx、pyyaml，再运行 python -m bricknet fetch-meshes。",
        ),
        gui=feature(
            "Windows 启动窗口",
            missing("tkinter _tkinter") + ([] if os.name == "nt" else ["Windows"]),
            "可用命令行运行。Windows 图形窗口需要带 Tk 的 Python。",
        ),
        preview=feature(
            "外观视图与三维导出",
            view,
            "安装 trimesh、pillow，按 experiments/phase4/README.md 准备 GLB 零件文件。",
        ),
        appearance=feature(
            "图文匹配",
            missing("transformers torch tokenizers") + siglip + ([] if not view else ["外观视图"]),
            "按 experiments/phase4/README.md 准备本地 SigLIP 2。跳过外观可加 --no-visual。",
        ),
        bricknet=feature(
            "BrickNet 自由生成、混合生成与预装部件",
            missing("torch transformers peft accelerate tokenizers") + neural + ([] if cuda else ["CUDA"]),
            "按 generators/README.md 准备 CUDA 和三组权重，也可以选结构化生成。",
        ),
        render=feature(
            "Blender 高清渲染",
            glb + ([] if _file(py) and bpy else ["独立 bpy 环境"]),
            "按 renderer/README.md 配置本地渲染环境。生成时可以先不渲染。",
        ),
    )


def arguments(parser):
    parser.add_argument("--data", type=Path, help="本次检查的 BrickNet 数据根目录")
    parser.add_argument("--json", action="store_true", help="显示完整的缺失清单")
    return parser


def report(args):
    result = check(args.data or root_path())
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"Python    {result['python']}\n数据目录  {result['data']}")
        print(f"按五种结构化车型所需的 {result['parts']} 种零件检查。只查包、文件和设备，不加载模型。")
        for row in result.values():
            if not isinstance(row, dict):
                continue
            print("  [齐备]" if row["ok"] else "  [缺少]", row["title"])
            if row["missing"]:
                count = len(row["missing"])
                print("         " + "、".join(row["missing"][:4]) + (f" 等 {count} 项" if count > 4 else ""))
                print("         " + row["hint"])
        if result["mechanical"]["ok"]:
            print('可试跑  python -m pipeline run --generator builder --prompt "一辆蓝色皮卡" --no-visual')
    return 0 if result["mechanical"]["ok"] else 2


def main(argv=None):
    return report(arguments(argparse.ArgumentParser(description="检查各功能所需的本地资源")).parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
