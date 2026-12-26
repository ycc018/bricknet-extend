"""Local BrickNet PT + SFT adapter. CUDA is required only when first sampled."""

import json
import os
from functools import cached_property
from hashlib import file_digest, sha256
from pathlib import Path

from . import BRICKNET_PREFIX, CAP, FULL_CAP

PARAMS = dict(temperature=0.8, top_k=20, top_p=0.95)
REFERENCE_FILES = "89ecb22f510817aa2acdaea0aac48c29f81fe2b7c5c8192c2b69fbe70ecea72c"


class BrickNetSampler:
    """Load local weights once and only if an action is dispatched."""

    supports_prefix = True
    full_cap = FULL_CAP

    def __init__(self, weights=None):
        base = Path(os.environ.get("BRICKNET_DATA", ".bricknet-data"))
        self.root = (
            Path(weights) if weights else base / "models" if (base / "models/Qwen3-0.6B").is_dir() else base
        )
        self.network = None
        self.dirs = tuple(self.root / x for x in ("Qwen3-0.6B", "BrickNet-0.6B-PT", "BrickNet-0.6B-SFT"))
        manifest = [
            (p.parent.name, p.name, p.stat().st_size, p.stat().st_mtime_ns)
            for folder in self.dirs
            for p in sorted(folder.glob("*"))
            if p.is_file()
        ]
        self.identity = (
            BRICKNET_PREFIX + sha256(json.dumps(manifest, ensure_ascii=False).encode()).hexdigest()
        )

    @cached_property
    def _reference_files(self):
        # A relocated copy should work. Do not mix in custom weights even
        # when a user keeps the default directory names or model identity.
        digest = sha256()
        try:
            for folder in self.dirs:
                for path in sorted(folder.glob("*"), key=lambda x: x.name.casefold()):
                    if path.suffix in (".json", ".safetensors"):
                        digest.update(path.name.encode())
                        with path.open("rb") as handle:
                            digest.update(file_digest(handle, "sha256").digest())
        except OSError:
            return False
        return digest.hexdigest() == REFERENCE_FILES

    def reference_compatible(self):
        return (CAP == 640 and PARAMS == dict(temperature=0.8, top_k=20, top_p=0.95)
                and self._reference_files)

    @cached_property
    def _tokenizer(self):
        from tokenizers import Tokenizer
        return Tokenizer.from_file(str(self.dirs[0] / "tokenizer.json"))

    def token_count(self, text):
        """Use the same explicit trailing newline boundary as _ids()."""
        def count(s):
            return len(self._tokenizer.encode(s, add_special_tokens=False).ids)

        return count(text[:-1]) + count("\n") if text.endswith("\n") else count(text)

    def _loaded(self):
        if self.network is None:
            for d in self.dirs:
                if not d.is_dir():
                    raise FileNotFoundError(f"缺少本地模型目录 {d}")
            import torch

            if not torch.cuda.is_available():
                raise RuntimeError("本机未提供 CUDA，无法调用 BrickNet 生成或续写")
            self.network = _network(self.root)
        return self.network

    def __call__(self, caption, prefix, seed):
        item = {"base": caption.strip() + "\n" + prefix, "forced": ""}
        return _draw(*self._loaded(), [item], seed, cap=CAP if prefix else self.full_cap)[0]


def trim(ids, stops, cap, paid):
    if not 0 <= paid < cap:
        raise ValueError("手动动作超出预算")
    allowed = cap - paid
    for i, token in enumerate(ids[:allowed]):
        if token in stops:
            return ids[: i + 1], False
    if len(ids) < allowed:
        raise ValueError("未终止且输出长度不足")
    return ids[:allowed], True


def _network(root=None):
    import peft
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    root = Path(root if root is not None else os.environ["BRICKNET_DATA"])
    base = root / "Qwen3-0.6B"
    tok = AutoTokenizer.from_pretrained(base, padding_side="left", local_files_only=True)
    tok.pad_token = tok.eos_token
    torch.backends.cuda.matmul.allow_tf32 = True
    net = AutoModelForCausalLM.from_pretrained(
        base, device_map={"": 0}, dtype="bfloat16", local_files_only=True
    )
    for kind in ("PT", "SFT"):
        net = peft.PeftModel.from_pretrained(
            net, root / ("BrickNet-0.6B-" + kind), local_files_only=True
        ).merge_and_unload()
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


def _draw(net, tok, items, seed, *, cap=CAP):
    import torch

    end = net.generation_config.eos_token_id
    stops = set(end if isinstance(end, (list, tuple)) else [end])
    added = [_ids(tok, x["forced"]) for x in items]
    inputs = [_ids(tok, x["base"]) + a for x, a in zip(items, added, strict=True)]
    if any(stops.intersection(a) for a in inputs):
        raise ValueError("前缀含终止符")
    length = max(map(len, inputs))
    pad = tok.pad_token_id
    ids = torch.tensor([[pad] * (length - len(a)) + a for a in inputs], device=net.device)
    mask = ids.ne(pad).long()
    torch.manual_seed(seed)
    with torch.inference_mode():
        output = net.generate(
            ids,
            attention_mask=mask,
            cache_implementation="static" if cap == CAP else "dynamic",
            disable_compile=True,
            do_sample=True,
            max_new_tokens=cap,
            **PARAMS,
        )
    results = []
    for j, data in enumerate(output[:, length:].tolist()):
        paid = len(added[j])
        seq, truncated = trim(data, stops, cap, paid)
        results.append(
            dict(
                **items[j],
                seed=seed,
                slot=j,
                cap=cap,
                params=PARAMS,
                paid=paid,
                tokens=paid + len(seq),
                truncated=truncated,
                continuation=tok.decode(seq, skip_special_tokens=True),
            )
        )
    return results
