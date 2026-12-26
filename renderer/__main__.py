import argparse
import os
from pathlib import Path

from .camera import DIRECTIONS

# 宽、高、Cycles 每像素最大采样数
QUALITY = {"preview": (800, 600, 8), "standard": (1920, 1440, 32), "high": (3840, 2880, 128)}


def default_meshes(root):
    """Match the Windows pipeline installation when the repository only has .gitkeep."""
    if os.environ.get("BRICKNET_DATA"):
        return Path(os.environ["BRICKNET_DATA"]) / "glb"
    local = root / ".bricknet-data" / "glb"
    shared = root.parent / "BrickNet" / "weights" / "glb"
    if not any(local.glob("*.glb")) and any(shared.glob("*.glb")):
        return shared
    return local


def main():
    parser = argparse.ArgumentParser(description="从 LDraw 装配生成高清 PNG 和可编辑的 Blender 场景")
    parser.add_argument("model", type=Path, help="平铺的 .ldr 文件")
    parser.add_argument("--quality", choices=QUALITY, default="standard")
    parser.add_argument("--views", choices=["all", *DIRECTIONS], default="all")
    parser.add_argument("--background", choices=["studio", "white", "transparent"], default="studio")
    parser.add_argument("--device", choices=["cpu", "gpu"], default="cpu")
    parser.add_argument("--output", type=Path, help="输出目录，默认 output/renderer/<模型名>")
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--glb-dir", type=Path, default=default_meshes(root), help="零件 .glb 文件所在目录")
    args = parser.parse_args()
    if args.model.suffix.lower() != ".ldr" or not args.model.is_file():
        parser.error(f"需要存在的 .ldr 文件，收到 {args.model}")
    if not args.glb_dir.is_dir():
        parser.error(f"找不到零件网格目录 {args.glb_dir}，请设置 --glb-dir")

    from .scene import render

    output = args.output or Path("output/renderer") / args.model.stem
    views = list(DIRECTIONS) if args.views == "all" else [args.views]
    render(args.model.resolve(), args.glb_dir.resolve(), output.resolve(),
           QUALITY[args.quality], views, args.background, args.device)


if __name__ == "__main__":
    main()
