"""可选的首件前瞻。复用加载好的 BrickNet 模型与分词器，仅读取原前缀。"""
from functools import lru_cache

from .first_action import Branch, Risk, check_action, expand, summarize


def _choices(logits):
    import torch
    from transformers.generation.logits_process import (
        TemperatureLogitsWarper, TopKLogitsWarper, TopPLogitsWarper,
    )

    scores = logits.float()
    for warper in (TemperatureLogitsWarper(.8), TopKLogitsWarper(20), TopPLogitsWarper(.95)):
        scores = warper(None, scores)
    probs = scores.softmax(-1)
    batch, tokens = torch.where(probs > 0)
    rows = [[] for _ in range(len(probs))]
    for i, token, mass in zip(batch.tolist(), tokens.tolist(), probs[batch, tokens].tolist()):
        rows[i].append((token, mass))
    return rows


def paths(model, tokenizer, prompt: str, *, width=8, limit=64):
    """输入应包含原始提示、完整保留动作和最后一个换行，不含待重写部分。"""
    import torch

    if (type(width) is not int or width < 1 or type(limit) is not int
            or not 1 <= limit <= 640 or not prompt.endswith("\n")):
        raise ValueError("需要正的分支数、有效展开上限和以换行结束的原前缀")
    ids = tokenizer.encode(prompt[:-1], add_special_tokens=False)
    ids += tokenizer.encode("\n", add_special_tokens=False)
    if tokenizer.decode(ids, skip_special_tokens=True) != prompt:
        raise ValueError("前缀分词与原始提示不一致")
    stops = model.generation_config.eos_token_id
    stop = set(stops if isinstance(stops, (tuple, list)) else [stops])
    if stop.intersection(ids):
        raise ValueError("提示中含终止符")

    def decode(t):
        return tokenizer.decode(list(t), skip_special_tokens=True)

    active = [((), 1.)]
    cache = None
    complete = []
    data = torch.tensor([ids], device=model.device)
    with torch.inference_mode():
        for _ in range(limit):
            output = model(data, past_key_values=cache, use_cache=True, logits_to_keep=1)
            cache = output.past_key_values
            choices = _choices(output.logits[:, -1, :])
            del output
            finished, pending = expand(active, choices, stop, decode, width)
            complete.extend(finished)
            if not pending:
                break
            loc = {seq: i for i, (seq, _) in enumerate(active)}
            cache.reorder_cache(torch.tensor([loc[seq[:-1]] for seq, _ in pending], device=model.device))
            data = torch.tensor([[seq[-1]] for seq, _ in pending], device=model.device)
            active = pending
    return complete


def inspect_next(model, tokenizer, caption: str, text: str, keep: int, *, width=8, limit=64) -> Risk:
    """先由 static_plan 校验可行位置，模型应为 eval 模式并使用本试验的生成配置。"""
    lines = text.splitlines(keepends=True)
    if type(keep) is not int or not 1 <= keep or 2 * keep - 1 >= len(lines) or not caption.strip():
        raise ValueError("需要原提示和可继续生成的原车前缀")
    prompt = caption + "\n" + "".join(lines[:2 * keep - 1])
    completed = paths(model, tokenizer, prompt, width=width, limit=limit)

    @lru_cache(maxsize=None)
    def classify(part):
        return check_action(text, keep, part).state

    return summarize(Branch(ids, mass, classify(part)) for part, mass, ids in completed)
