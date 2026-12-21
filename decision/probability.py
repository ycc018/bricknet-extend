"""从可比旧车估计一次静态修复的初筛概率，再用当前原车同位置的真实尝试更新。"""
from dataclasses import dataclass
from math import isfinite, log1p
from typing import Iterable

from .gain import Batch

METHODS = ("pooled", "role", "distance", "wheels", "structure")
# 实验上下文。更换权重、目标、温度、截断、验证器或回退方式时必须登记新的标识。
EXPERIMENT = "bricknet06-pt-sft-t08-k20-p95-640-fourtire-static-v1"


@dataclass(frozen=True)
class Profile:
    """同一类回退动作。只放立刻可见的信息，case 要绑定原车版本，group 标识描述。"""
    case: str
    group: str
    arm: str
    keep: int
    parts: int
    tyres: int
    rims: int
    collisions: int
    duplicates: int
    mechanism_fail: int
    family: str = EXPERIMENT

    def __post_init__(self):
        if not all(isinstance(k, str) and k.strip() for k in (self.case, self.group, self.family)):
            raise ValueError("需要原车版本、描述组和实验配置")
        values = (self.keep, self.parts, self.tyres, self.rims, self.collisions,
                  self.duplicates, self.mechanism_fail)
        if (self.arm not in ("A", "B") or any(type(v) is not int or v < 0 for v in values)
                or not 0 < self.keep < self.parts or max(self.tyres, self.rims) > 4
                or self.tyres + self.rims > self.keep or self.collisions == 0 or self.mechanism_fail > 1):
            raise ValueError("需要有效的静态冲突、可行前缀和原始结构统计")


@dataclass(frozen=True)
class History:
    profile: Profile
    attempts: int
    hits: int

    def __post_init__(self):
        if (not isinstance(self.profile, Profile) or type(self.hits) is not int
                or type(self.attempts) is not int or self.attempts < 1 or not 0 <= self.hits <= self.attempts):
            raise ValueError("一辆车同一位置的成功次数不能超出真实尝试次数")


@dataclass(frozen=True)
class Prediction:
    probability: float | None
    reason: str
    prior: float | None
    attempts: int
    hits: int


def _rate(data):
    h = sum(row.hits for row in data)
    n = sum(row.attempts for row in data)
    # 只有完全分离时才对原始基线作边界保护，避免下一次被判为必然。
    return h / n if 0 < h < n else (h + .5) / (n + 1)


def _structure(data, target):
    """带 L2 正则的二项逻辑回归。固定特征尺度和惩罚，截距不正则化。"""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit

    def features(p):
        return [1, int(p.arm == "A"), p.keep / p.parts, (p.parts - p.keep) / 40,
                (p.tyres + p.rims) / 8, log1p(p.collisions) / 4,
                int(p.duplicates > 0), p.mechanism_fail]

    x = np.array([features(row.profile) for row in data])
    n = np.array([row.attempts for row in data])
    h = np.array([row.hits for row in data])
    if h.sum() in (0, n.sum()):
        return _rate(data)

    def objective(beta):
        z = x @ beta
        loss = np.sum(n * np.logaddexp(0, z) - h * z) + beta[1:] @ beta[1:]
        grad = x.T @ (n * expit(z) - h)
        grad[1:] += 2 * beta[1:]
        return loss, grad

    result = minimize(objective, np.zeros(x.shape[1]), method="L-BFGS-B", jac=True,
                      options={"ftol": 1e-13, "gtol": 1e-8})
    if not result.success or not np.isfinite(result.fun):
        raise ValueError("概率模型未收敛")
    return float(expit(np.dot(features(target), result.x)))


def forecast(history: Iterable[History], target: Profile, method: str) -> float | None:
    """跨描述冷启动。调用方先按故障证据筛去不可行位置，提前排除同描述样本。

    同一个 context 的多次尝试须先按原车与切点去重汇总。没有可比历史返回 None。
    """
    if method not in METHODS:
        raise ValueError("未知估计方法")
    data = sorted((r for r in history if r.profile.family == target.family),
                  key=lambda r: (r.profile.case, r.profile.keep))
    if not data:
        return None
    if any(r.profile.case == target.case or r.profile.group == target.group for r in data):
        raise ValueError("训练集含目标原车或保留的描述组")
    if len({(r.profile.case, r.profile.keep) for r in data}) != len(data):
        raise ValueError("同一原车和位置只能有一条汇总")
    if method == "pooled":
        return _rate(data)
    if method == "role":
        return _rate([r for r in data if r.profile.arm == target.arm] or data)
    if method == "distance":
        hits = attempts = 0.0
        for r in data:
            p = r.profile
            d = abs(p.keep - target.keep) + abs((p.parts - p.keep) - (target.parts - target.keep))
            hits += r.hits / (1 + d)
            attempts += r.attempts / (1 + d)
        return hits / attempts if 0 < hits < attempts else _rate(data)
    if method == "wheels":
        # 小组向全体频率收缩。48 为预先固定的平滑系数，不计入真实样本量。
        peers = [r for r in data if min(3, r.profile.tyres) == min(3, target.tyres)]
        return (sum(r.hits for r in peers) + 48 * _rate(data)) / (sum(r.attempts for r in peers) + 48)
    return _structure(data, target)


def update(prior: float | None, strength: float, history: Iterable[Batch], *,
           context: str, keep: int, cap: int) -> Prediction:
    """原车同一版本同一前缀的新观测。prior 只能来自当前尝试以外的证据。"""
    if (type(strength) not in (int, float) or not isfinite(strength) or strength <= 0
            or (prior is not None and (type(prior) not in (int, float) or not 0 < prior < 1))
            or not isinstance(context, str) or not context.strip()
            or type(keep) is not int or keep < 1 or type(cap) is not int or cap < 1):
        raise ValueError("更新需要有效上下文、正的先验强度和介于 0 与 1 的先验")
    observed = [r for r in history if (r.context, r.keep, r.cap) == (context, keep, cap)]
    if len({r.seed for r in observed}) != len(observed):
        raise ValueError("同一批次不能重复计数")
    n = sum(r.attempts for r in observed)
    h = sum(r.progress for r in observed)
    if prior is None:
        return Prediction(h / n if n else None, "local_frequency" if n else "no_evidence", None, n, h)
    if not n:
        return Prediction(prior, "borrowed", prior, 0, 0)
    return Prediction((strength * prior + h) / (strength + n), "updated", prior, n, h)
