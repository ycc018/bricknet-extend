"""Small Windows form for starting a normal, local BrickNet pipeline task."""

import os
import secrets
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from pipeline import cli

EXAMPLE = (
    "A small red car with a front hood, a clear windshield, a cab and a roof. "
    "It has four black wheels on two parallel axles, two in front and two in the rear."
)
FLAT_PROMPT = (
    "A simple four-wheeled car with a flat rectangular chassis, four identical black rubber tires "
    "mounted on two parallel axles, two wheels at the front and two at the rear."
)
SAMPLES = {"car": ("C03-refit.ldr", EXAMPLE), "flat": ("C03-flat.ldr", FLAT_PROMPT)}
RENDER = {"显卡 GPU": "gpu", "处理器 CPU": "cpu", "不渲染": "off"}
MAX_ATTEMPTS = 999
INITIAL, ROLLBACKS, RESAMPLES = "1", "0", "5"


def _render_options(render):
    return [] if render == "off" else ["--render", "--render-device", render]


def refit_arguments(source, *, render):
    if not (source / "state.json").is_file():
        raise ValueError("请选择含有 state.json 的原任务文件夹。")
    return ["refit", str(source), *_render_options(render)]


def sample_arguments(key, *, render):
    """Explicit file replay, independent of free generation and its sampling settings."""
    if key not in SAMPLES:
        raise ValueError("未知的双轴改装样例")
    name, prompt = SAMPLES[key]
    model = Path(__file__).resolve().parents[1] / "experiments" / "c03-refit" / name
    return ["run", str(model), f"--prompt={prompt}", *_render_options(render)]


def arguments(
    prompt, *, count=INITIAL, rollbacks=ROLLBACKS, resamples=RESAMPLES, compare=True, render="gpu", seed=""
):
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("请先写一句小车描述。")
    # Keep the prompt in a single argv entry, never interpolate it in a batch command.
    args = ["run", f"--prompt={prompt}"]
    for flag, label, value, minimum in (
        ("--count", "首批候选", count, 1),
        ("--rollbacks", "回滚上限", rollbacks, 0),
        ("--resamples", "补采样上限", resamples, 0),
    ):
        value = value.strip()
        if not value.isdecimal() or len(value) > 3 or not minimum <= int(value) <= MAX_ATTEMPTS:
            raise ValueError(f"{label}请填 {minimum} 至 {MAX_ATTEMPTS} 之间的整数。")
        args.extend([flag, value])
    seed = seed.strip()
    if seed and (not seed.isdecimal() or len(seed) > 10 or int(seed) >= 2**32):
        raise ValueError("随机种子请留空，或填 0 至 4294967295 之间的整数。")
    args.extend(["--seed", seed or str(secrets.randbelow(2**31))])
    if compare:
        args.append("--compare")
    return args + _render_options(render)


def ask():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("BrickNet  ·  生成小车")
    root.resizable(False, False)
    root.configure(bg="white", padx=26, pady=22)
    font = ("Microsoft YaHei UI", 10)
    result = None

    tk.Label(
        root, text="你想搭一辆什么样的小车？", bg="white", fg="#17243a", font=(font[0], 15, "bold")
    ).pack(anchor="w")
    tk.Label(
        root, text="直接试试示例，或换成自己的描述。建议用英文。", bg="white", fg="#52627a", font=font
    ).pack(anchor="w", pady=(4, 12))
    prompt = tk.Text(
        root,
        font=("Microsoft YaHei UI", 11),
        width=54,
        height=4,
        wrap="word",
        undo=True,
        padx=10,
        pady=9,
        bd=0,
        highlightthickness=1,
        highlightbackground="#bdc8d8",
        highlightcolor="#2563ca",
        fg="#17243a",
    )
    prompt.insert("1.0", EXAMPLE)
    prompt.pack(fill="x")

    options = tk.Frame(root, bg="white")
    numbers = {}
    for i, (key, label, initial) in enumerate(
        (
            ("count", "首批候选", INITIAL),
            ("rollbacks", "最多回滚", ROLLBACKS),
            ("resamples", "最多补采样", RESAMPLES),
        )
    ):
        tk.Label(options, text=label, bg="white", font=font).grid(row=0, column=2 * i, sticky="w")
        spin = ttk.Spinbox(options, from_=int(key == "count"), to=MAX_ATTEMPTS, width=4, font=font)
        spin.set(initial)
        spin.grid(row=0, column=2 * i + 1, sticky="w", padx=(6, 0))
        options.columnconfigure(2 * i + 1, weight=1)
        numbers[key] = spin
    tk.Label(options, text="渲染设备", bg="white", font=font).grid(row=1, column=0, pady=12)
    device = ttk.Combobox(options, values=list(RENDER), state="readonly", font=font, width=12)
    device.current(0)
    device.grid(row=1, column=1, columnspan=2, sticky="w", padx=(6, 0))
    compare = tk.BooleanVar(value=True)
    tk.Checkbutton(
        options, text="生成修复对比页", variable=compare, font=font, bg="white", activebackground="white"
    ).grid(row=1, column=3, columnspan=3, sticky="w")
    tk.Label(options, text="随机种子", bg="white", font=font).grid(row=2, column=0, sticky="w")
    seed = ttk.Entry(options, width=14, font=font)
    seed.grid(row=2, column=1, columnspan=2, sticky="w", padx=(6, 0))
    tk.Label(options, text="留空随机，填旧种子可复跑", bg="white", fg="#52627a", font=font).grid(
        row=2, column=3, columnspan=3, sticky="w"
    )
    actions = tk.Frame(root, bg="white")
    actions.pack(fill="x", pady=(18, 0))

    def toggle():
        if options.winfo_manager():
            options.pack_forget()
            more.config(text="更多设置  ＋")
        else:
            options.pack(before=actions, fill="x", pady=(14, 0))
            more.config(text="收起设置  －")

    def submit(event=None):
        nonlocal result
        try:
            result = arguments(
                prompt.get("1.0", "end-1c"),
                render=RENDER[device.get()],
                compare=compare.get(),
                seed=seed.get(),
                **{k: v.get() for k, v in numbers.items()},
            )
        except ValueError as exc:
            messagebox.showwarning("检查输入", str(exc), parent=root)
        else:
            root.destroy()
        return "break"

    def replay(key):
        nonlocal result
        result = sample_arguments(key, render=RENDER[device.get()])
        root.destroy()

    def refit():
        nonlocal result
        selected = filedialog.askdirectory(
            parent=root,
            title="选择原任务文件夹，复验可改装的卡扣轮小车",
            initialdir=str(Path("output/pipeline").resolve()),
            mustexist=True,
        )
        if selected:
            try:
                result = refit_arguments(Path(selected), render=RENDER[device.get()])
            except ValueError as exc:
                messagebox.showwarning("检查任务目录", str(exc), parent=root)
            else:
                root.destroy()

    more = tk.Button(
        actions,
        text="更多设置  ＋",
        command=toggle,
        bg="white",
        fg="#31567f",
        activebackground="#edf3fb",
        font=font,
        bd=0,
        cursor="hand2",
    )
    more.pack(side="left")
    tk.Button(
        actions,
        text="开始生成",
        command=submit,
        font=(font[0], 11, "bold"),
        bd=0,
        bg="#215dcc",
        activebackground="#1646a4",
        fg="white",
        activeforeground="white",
        padx=23,
        pady=8,
        cursor="hand2",
    ).pack(side="right")
    tk.Button(
        actions,
        text="改装已有任务…",
        command=refit,
        bg="white",
        fg="#31567f",
        activebackground="#edf3fb",
        font=font,
        bd=0,
        cursor="hand2",
    ).pack(side="left", padx=17)
    ttk.Separator(root).pack(fill="x", pady=(18, 10))
    samples = tk.Frame(root, bg="white")
    samples.pack(fill="x")
    tk.Label(samples, text="双轴改装样例  ·  用固定描述复验", font=font, bg="white", fg="#52627a").pack(
        side="left"
    )
    for key, text in (("flat", "平底盘"), ("car", "红色成车")):
        tk.Button(
            samples,
            text=text,
            command=lambda k=key: replay(k),
            font=font,
            bg="#eef3fa",
            fg="#204d83",
            activebackground="#dce8fa",
            bd=0,
            padx=12,
            pady=5,
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))
    root.bind("<Escape>", lambda _: root.destroy())
    prompt.bind("<Control-Return>", submit)
    root.update_idletasks()
    root.geometry(
        f"+{max(0, (root.winfo_screenwidth()-root.winfo_reqwidth())//2)}"
        f"+{max(0, (root.winfo_screenheight()-root.winfo_reqheight())//3)}"
    )
    prompt.focus_set()
    root.mainloop()
    return result


def open_folder(folder):
    os.startfile(folder.resolve())


def main(output=Path("output/pipeline")):
    args = ask()
    if args is None:
        return 0
    folder = output / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:12])
    parsed = cli.parser().parse_args(args)
    if parsed.command == "refit":
        print("正在按原任务描述改装卡扣轮并重新验证。原任务保持不变。")
    elif parsed.paths:
        print("正在复验双轴改装样例。使用样例的固定描述，不调用生成器。")
    else:
        print("正在使用 BrickNet 自由生成并验证小车。")
    print("请保留此窗口。结束后会自动打开结果目录。")
    print("13 项全过才交付。只缺卡扣防脱证据的候选会单列为待实物验证。详情见 README.md。")
    code = cli.main([*args, "--out", str(folder)])
    if (folder / "README.md").is_file():
        try:
            open_folder(folder)
        except OSError:
            print("请手动打开结果目录", folder.resolve())
            return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
