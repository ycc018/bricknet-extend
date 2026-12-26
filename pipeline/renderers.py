"""Invoke the team's renderer in its own Python process, outside the verifier."""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from decision.contract import require

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Renderer:
    name: str
    python: Path
    timeout: int = 3600
    device: str = "cpu"
    views: str = "perspective"
    background: str = "studio"

    def __post_init__(self):
        require(all(part.isidentifier() for part in self.name.split(".")), "渲染器须为可信的 Python 模块名")
        require(self.timeout > 0, "渲染超时必须大于 0")
        require(self.device in ("gpu", "cpu"), "不支持的渲染设备")
        require(self.views in ("perspective", "all"), "需包含主视角")
        require(self.background in ("studio", "white", "transparent"), "不支持的背景")

    def __call__(self, model: Path, directory: Path, quality: str) -> Path:
        args = [
            self.python,
            "-B",
            "-m",
            self.name,
            model,
            "--quality",
            quality,
            "--views",
            self.views,
            "--background",
            self.background,
            "--device",
            self.device,
            "--output",
            directory,
        ]
        run_process(args, directory, self.timeout)
        return directory / "perspective.png"


def prepare_device(engine, renderer):
    """Return idle PyTorch allocations to CUDA before the separate Blender process starts."""
    if (not isinstance(renderer, Renderer) or renderer.device != "gpu"
            or engine.state["status"] not in ("DELIVERED", "STOPPED")):
        return
    from generators.bricknet import BrickNetSampler

    if isinstance(engine.sampler, BrickNetSampler):
        engine.sampler.network = None
    cached = getattr(sys.modules.get("verifier.visual"), "load_siglip", None)
    if hasattr(cached, "cache_clear"):
        cached.cache_clear()
    cuda = getattr(sys.modules.get("torch"), "cuda", None)
    if cuda is not None and cuda.is_initialized():
        import gc

        gc.collect()
        cuda.empty_cache()


def run_process(args, directory, timeout):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if env.get("BRICKNET_DATA"):
        env["BRICKNET_DATA"] = str(Path(env["BRICKNET_DATA"]).resolve())
    if not args[0].is_file():
        raise FileNotFoundError(f"找不到渲染解释器 {args[0]}，可用 --render-python 指定")
    print(f"开始渲染　{directory}", flush=True)
    with (directory / "stderr.log").open("xb") as log:
        subprocess.run(
            args,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
            check=True,
            timeout=timeout,
        )


def resolve(args):
    """Only execute a renderer chosen by the caller, never by an incoming model or report."""
    name = args.renderer
    if not name:
        return None
    python = args.render_python
    if python is None:
        python = (
            ROOT / ".bricknet-render-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if name == "renderer"
            else Path(sys.executable)
        )
    # Preserve the venv's Python symlink on POSIX.
    return Renderer(
        name,
        python.absolute(),
        args.render_timeout,
        args.render_device,
        args.render_views,
        args.render_background,
    )
