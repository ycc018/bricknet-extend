import argparse
import json
from pathlib import Path

from . import DEFAULT_CONFIG, verify


parser = argparse.ArgumentParser(description="检查 LDraw 结构、独立转轴、限位和旋转干涉")
parser.add_argument("model", type=Path)
parser.add_argument("--wheels", type=int, help="要求的车轮数，省略时不限制数量")
parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
parser.add_argument("-o", "--output", type=Path, help="保存 UTF-8 JSON 报告")
args = parser.parse_args()
if args.output and args.output.resolve() == args.model.resolve():
    parser.error("报告路径不能与输入模型相同")

report = verify(args.model.read_text(encoding="utf-8-sig"), required_wheels=args.wheels, config=args.config)
report["source"] = str(args.model)
data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
if args.output:
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(data + "\n", encoding="utf-8")
    print(f"{report['status']}  {args.model}  ->  {args.output}")
    for name, check in report["checks"].items():
        print(f"  {name}: {check['status']}")
    if report["checks"]["parse"]["status"] == "PASS":
        for i, joint in enumerate(report["joints"]):
            role = "target" if joint["target"] else "diagnostic"
            rotation, axial = joint["rotation"], joint["axial"]
            details = ""
            if "reason" in rotation:
                details += f"  {rotation['reason']}"
            if "axial_play_ldu" in axial:
                details += f"  play={axial['axial_play_ldu']:.2f} LDU"
            if "reason" in axial and axial["reason"] != rotation.get("reason"):
                details += f"  {axial['reason']}"
            print(f"  joint {i} ({role}): {joint['status']}  constraint={joint['constraint_status']}  "
                  f"rotation={rotation['status']}  axial={axial['status']}{details}")
else:
    print(data)
