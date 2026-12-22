import argparse
import json
from pathlib import Path

from . import DEFAULT_CONFIG, verify
from .contract import verify_request


parser = argparse.ArgumentParser(description="检查 LDraw 结构、独立转轴、限位和旋转干涉")
parser.add_argument("model", type=Path, help="v0.1 请求 .json 或单个平铺模型 .ldr")
parser.add_argument("--wheels", type=int, help="要求的车轮数，省略时不限制数量")
parser.add_argument("--roll", action="store_true", help="追加静置及水平直行滚动检查")
parser.add_argument("--gravity", action="store_true", help="对 LDraw 模型追加稳定性、轮位接地与底盘间隙检查")
parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
parser.add_argument("-o", "--output", type=Path, help="保存 UTF-8 JSON 报告")
args = parser.parse_args()
if args.output and args.output.resolve() == args.model.resolve():
    parser.error("报告路径不能与输入文件相同")

is_request = args.model.suffix.lower() == ".json"
if is_request:
    if args.gravity or args.roll:
        parser.error("请在请求中指定 stability、ground_contact 或 straight_roll，不能同时使用 --gravity 或 --roll")
    if args.wheels is not None:
        parser.error("请求中的轮数由 wheel_count.expected 指定，不能同时使用 --wheels")
    if args.output and args.output.resolve().suffix.lower() == ".ldr":
        parser.error("不能将报告写入 LDraw 模型文件")
    views_dir = args.output.with_suffix(".views") if args.output else None
    report = verify_request(args.model, config=args.config, views_dir=views_dir)
else:
    report = verify(args.model.read_text(encoding="utf-8-sig"), required_wheels=args.wheels,
                    config=args.config, gravity=args.gravity, roll=args.roll)
    report["source"] = str(args.model)
data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
if args.output:
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(data + "\n", encoding="utf-8")
    if is_request:
        print(f"{report['request_id']}  ->  {args.output}")
        for row in report["results"]:
            print(f"  {row['check']}: {row['status']}  {row['code']}")
        for name in report["unsupported"]:
            print(f"  {name}: unsupported")
        raise SystemExit(0)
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
