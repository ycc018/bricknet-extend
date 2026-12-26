"""Frozen before drawing any of the second cohort. Each type runs on both wheelbases."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Cohort:
    prompts: tuple[str, ...]
    labels: tuple[str, ...]
    first_seed: int
    prefix: str = ""

    @property
    def draws(self):
        return tuple((self.first_seed + i, prompt) for i, prompt in enumerate(self.prompts * 2))

    def archive(self, mode):
        stem = {"bricknet": "fresh", "hybrid": "hybrid", "guided": "guided"}[mode]
        return Path(__file__).with_name(f"{self.prefix}{stem}40.jsonl.gz")


DEV = Cohort(
    (
        "A compact blue car with a flat hood and a white roof on four black tires.",
        "A small yellow pickup with a single cabin, a flat open cargo bed and four wheels.",
        "A red two-seat go-kart with a steering wheel and four rubber tires.",
        "A simple green four-wheeled vehicle with two axles and a sloped windshield.",
        "A low orange racing car with a small rear wing and four black wheels.",
    ),
    ("蓝色小车", "黄色皮卡", "红色卡丁车", "绿色四轮车", "橙色赛车"),
    971001,
)

HOLDOUT = Cohort(
    (
        "A yellow sedan with a black roof, a clear windshield and four black tires.",
        "A green pickup truck with an open cargo bed behind the cab and four wheels.",
        "A blue single-seat go-kart with a steering wheel in front of the seat and four wheels.",
        "A white police car with a light bar on top and four black tires.",
        "A red sports car with a black rear spoiler and four wheels.",
    ),
    ("黄色轿车", "绿色皮卡", "蓝色卡丁车", "白色警车", "红色跑车"),
    985201,
    "holdout-",
)


def cohort(name):
    if name == "dev":
        return DEV
    if name == "holdout":
        return HOLDOUT
    raise ValueError("未知的采样批次")
