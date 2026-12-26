"""Example standalone adapter using the verifier team's fixed two-axle test chassis."""

from pathlib import Path

from requirements_parser import PALETTE, body_color


class Chassis:
    identity = "example-chassis-v1"
    supports_prefix = False
    full_cap = 0

    def __init__(self):
        path = Path(__file__).resolve().parents[1] / "tests/models/two-axles-tyres.ldr"
        self.template = path.read_text(encoding="utf-8")

    def __call__(self, prompt, prefix, seed):
        if prefix:
            raise ValueError("此示例只支持生成完整底盘")
        color = PALETTE.get(body_color(prompt), 4)
        ldr = self.template.replace("\n1 4 ", f"\n1 {color} ")
        return {"ldr": ldr, "tokens": 0, "truncated": False}


def create(*, weights=None):
    return Chassis()
