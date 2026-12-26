"""Public adapter boundary. No model, verifier or decision imports at startup."""

from importlib import import_module
from pathlib import Path
from typing import Protocol, TypedDict

CAP = 640
FULL_CAP = 4096
BRICKNET_PREFIX = "bricknet-pt-sft-"


def history_parameters(identity: str) -> dict | None:
    """Preserve existing BrickNet rollback keys. Plugins version their own identity."""
    if identity.startswith(BRICKNET_PREFIX):
        from .bricknet import PARAMS

        return PARAMS
    return None


def full_cap(adapter) -> int:
    """Old suffix samplers and external adapters without a cap keep the legacy ceiling."""
    cap = getattr(adapter, "full_cap", CAP)
    if type(cap) is not int or not 0 <= cap <= FULL_CAP:
        raise ValueError("生成器 full_cap 应在 0 到 4096 之间")
    return cap


class Sequence(TypedDict):
    continuation: str
    tokens: int
    truncated: bool


class Assembly(TypedDict):
    ldr: str
    tokens: int
    truncated: bool


class Rejected(TypedDict):
    rejected: str
    tokens: int
    truncated: bool


class Generator(Protocol):
    identity: str
    supports_prefix: bool

    def __call__(self, prompt: str, prefix: str, seed: int) -> Sequence | Assembly | Rejected:
        """Empty prefix requests a full car. Otherwise return just the missing suffix."""
        ...


def resolve(spec: str, weights: Path | None = None) -> Generator:
    """Load a trusted CLI selection. Never resolve plugin paths from task files."""
    if spec == "bricknet":
        from .bricknet import BrickNetSampler

        return BrickNetSampler(weights)
    if spec == "builder":
        from .builder import create

        return create(weights=weights)
    if spec == "hybrid":
        from .hybrid import Hybrid

        return Hybrid(weights)
    if spec == "guided":
        from .guided import Guided

        return Guided(weights)
    module, sep, name = spec.partition(":")
    if not sep or not name.isidentifier() or not all(part.isidentifier() for part in module.split(".")):
        raise ValueError("生成器名称应为 bricknet、builder、hybrid、guided 或 模块名:工厂函数")
    factory = getattr(import_module(module), name, None)
    if not callable(factory):
        raise ValueError(f"找不到生成器工厂 {spec}")
    plugin = factory(weights=weights)
    identity = getattr(plugin, "identity", None)
    if not callable(plugin) or not isinstance(identity, str) or not identity.strip():
        raise ValueError("生成器应可调用，并提供非空的 identity")
    if type(getattr(plugin, "supports_prefix", None)) is not bool:
        raise ValueError("生成器必须声明 supports_prefix")
    full_cap(plugin)
    return plugin
