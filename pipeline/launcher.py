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
MODES = {"结构化生成": "builder", "混合生成": "hybrid", "预装部件": "guided", "BrickNet 自由生成": "bricknet"}
EXAMPLES = {
    "轿车": ("一辆蓝色小轿车，白色车顶，四只黑色轮胎。", "A compact blue car with a flat hood and a white roof on four black tires."),
    "卡丁车": ("红色双座卡丁车，带方向盘和四只橡胶轮胎。", "A red two-seat go-kart with a steering wheel and four rubber tires."),
    "皮卡": ("一辆黄色皮卡，有挡风玻璃、敞开式货斗和四个黑色车轮。", "A yellow pickup truck with a windshield, an open cargo bed and four black tires."),
    "跑车": ("一辆橙色跑车，带黑色尾翼和四个黑色车轮。", "A small orange sports car with a black rear spoiler and four black wheels."),
    "警车": ("一辆白色警车，带红蓝警灯和四个黑色车轮。", "A white police car with a red and blue light bar and four black wheels."),
}
MAX_ATTEMPTS = 999
INITIAL, ROLLBACKS, RESAMPLES = "1", "0", "5"


def prompt_example(key, generator):
    return EXAMPLES[key][int(generator == "bricknet")]


def example_caption(text):
    """Only suggest a translation for an unedited built-in example."""
    for kind, (zh, en) in EXAMPLES.items():
        if text.strip() == zh:
            if kind == "轿车":
                return "A small blue sedan with a white roof and four black tires."
            if kind == "跑车":
                return "An orange sports car with a black rear spoiler and four black wheels."
            if kind == "皮卡":
                return "A yellow pickup truck with a windshield, an open cargo bed and four black wheels."
            return en
    return ""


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


def import_arguments(
    files, *, prompt="", render="off", mechanical=True, paint=True, compare=True, visual=True
):
    """Existing files never trigger sampling. A blank prompt allows JSONL metadata to apply."""
    paths = [Path(p).resolve() for p in files]
    if (
        not paths
        or len(set(paths)) != len(paths)
        or any(not p.is_file() or p.suffix.lower() not in {".ldr", ".path", ".jsonl"} for p in paths)
    ):
        raise ValueError("请选择一个或多个不同的 .ldr、.path 或 .jsonl 文件。")
    args = ["run", *map(str, paths)]
    if prompt.strip():
        args.append("--prompt=" + prompt.strip())
    if mechanical:
        args.append("--mechanical")
    if paint and visual:
        args.append("--paint")
    if not visual:
        args.append("--no-visual")
    if compare:
        args.append("--compare")
    return args + _render_options(render)


def arguments(
    prompt,
    *,
    count=INITIAL,
    rollbacks=ROLLBACKS,
    resamples=RESAMPLES,
    compare=True,
    render="gpu",
    seed="",
    generator="bricknet",
    mechanical=True,
    paint=True,
    visual=True,
    prefer_visual=False,
    visual_prompt="",
):
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("请先写一句小车描述。")
    # Keep the prompt in a single argv entry, never interpolate it in a batch command.
    if generator not in MODES.values():
        raise ValueError("请选择窗口里的生成方式")
    if generator in ("builder", "hybrid", "guided"):
        from generators.builder import describe

        describe(prompt)
        rollbacks = "0"
    if generator == "builder":
        resamples = "0"
        if count.strip() not in {"1", "2"}:
            raise ValueError("结构化生成的首批候选请填 1 或 2。")
    args = ["run", f"--prompt={prompt}", "--generator", generator]
    if visual and visual_prompt.strip() and visual_prompt.strip() != prompt:
        args.append("--visual-prompt=" + visual_prompt.strip())
    if prefer_visual and visual and generator != "builder" and resamples.strip() != "0":
        args.append("--prefer-visual")
    if mechanical:
        args.append("--mechanical")
    if paint and visual:
        args.append("--paint")
    if not visual:
        args.append("--no-visual")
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
    modes = tk.Frame(root, bg="white")
    modes.pack(fill="x", pady=(12, 4))
    mode = tk.StringVar(value="builder")
    for title, name in MODES.items():
        tk.Radiobutton(
            modes,
            text=title,
            value=name,
            variable=mode,
            bg="white",
            fg="#22334c",
            activebackground="white",
            font=font,
        ).pack(side="left", padx=(0, 16))
    hint = tk.Label(root, justify="left", anchor="w", bg="white", fg="#52627a", font=font)
    hint.pack(anchor="w", pady=(3, 11))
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
    quick = tk.Frame(root, bg="white")
    quick.pack(fill="x", pady=(7, 0))
    tk.Label(quick, text="填入示例", font=font, bg="white", fg="#52627a").pack(side="left")
    preset = None
    visual_caption = tk.StringVar()
    last_input = EXAMPLE

    def edited(*_):
        nonlocal last_input
        value = prompt.get("1.0", "end-1c")
        if last_input != value:
            # A custom translation for a previous request cannot score a new one.
            visual_caption.set(example_caption(value))
            last_input = value
        if prompt.edit_modified():
            prompt.edit_modified(False)

    prompt.edit_modified(False)
    prompt.bind("<<Modified>>", edited)

    def set_prompt(key):
        nonlocal preset
        prompt.edit_separator()
        prompt.delete("1.0", "end")
        prompt.insert("1.0", prompt_example(key, mode.get()))
        prompt.edit_separator()
        edited()
        preset = key
        prompt.focus_set()

    for title in EXAMPLES:
        tk.Button(quick, text=title, command=lambda k=title: set_prompt(k), font=font, bg="white",
                  fg="#215dcc", activebackground="#eef3fa", bd=0, padx=8, cursor="hand2").pack(side="left")

    scoring = tk.Frame(root, bg="white")
    scoring.pack(fill="x", pady=(6, 0))
    tk.Label(scoring, text="图文评分", font=font, bg="white", fg="#52627a").pack(side="left")
    caption_input = ttk.Entry(scoring, textvariable=visual_caption, font=font, width=34)
    caption_input.pack(side="left", fill="x", expand=True, padx=(8, 9))
    tk.Label(scoring, text="可填英文，留空用原文", font=font, bg="white", fg="#52627a").pack(side="right")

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
    device.current(2)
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
    mechanical, paint, visual = (tk.BooleanVar(value=True) for _ in range(3))
    for col, label, flag in ((0, "允许机械改装并复验", mechanical), (3, "按描述调整车身主色", paint)):
        control = tk.Checkbutton(
            options, text=label, variable=flag, bg="white", activebackground="white", font=font
        )
        control.grid(row=3, column=col, columnspan=3, sticky="w", pady=(10, 0))
        if flag is paint:
            paint_control = control
    prefer_visual = tk.BooleanVar(value=False)

    def refresh_visual():
        paint_control.configure(state="normal" if visual.get() else "disabled")
        caption_input.configure(state="normal" if visual.get() else "disabled")
        retry_control.configure(state="normal" if visual.get() and mode.get() != "builder" else "disabled")

    tk.Checkbutton(
        options,
        text="验证主色和图文匹配",
        variable=visual,
        bg="white",
        activebackground="white",
        command=refresh_visual,
        font=font,
    ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
    retry_control = tk.Checkbutton(
        options,
        text="外观不符时继续补采样",
        variable=prefer_visual,
        bg="white",
        activebackground="white",
        font=font,
    )
    retry_control.grid(row=4, column=3, columnspan=3, sticky="w", pady=(4, 0))

    def refresh(*_):
        if (preset and prompt.get("1.0", "end-1c") in EXAMPLES[preset]
                and prompt.get("1.0", "end-1c") != prompt_example(preset, mode.get())):
            set_prompt(preset)
        structured = mode.get() == "builder"
        hybrid = mode.get() in ("hybrid", "guided")
        refresh_visual()
        hint.config(
            text=(
                "按装配规则搭建。支持轿车、跑车、警车、皮卡和卡丁车，可用中文。"
                if structured
                else "预装车型部件，由 BrickNet 补全车身。需要 CUDA 和模型权重。"
                if mode.get() == "guided"
                else "固定四轮底盘，用 BrickNet 搭车身。需要 CUDA 和模型权重。"
                if hybrid
                else "调用本地模型，建议使用英文描述。需要 CUDA 和模型权重。"
            )
        )
        for key in ("rollbacks", "resamples"):
            numbers[key].configure(state="normal")
            disabled = structured or (hybrid and key == "rollbacks")
            numbers[key].set("0" if disabled else ROLLBACKS if key == "rollbacks" else RESAMPLES)
            if disabled:
                numbers[key].configure(state="disabled")
        numbers["count"].configure(to=2 if structured else MAX_ATTEMPTS)
        if structured and numbers["count"].get() not in {"1", "2"}:
            numbers["count"].set("1")

    mode.trace_add("write", refresh)
    refresh()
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
        edited()
        try:
            result = arguments(
                prompt.get("1.0", "end-1c"),
                render=RENDER[device.get()],
                compare=compare.get(),
                seed=seed.get(),
                generator=mode.get(),
                prefer_visual=prefer_visual.get(),
                visual_prompt=visual_caption.get(),
                mechanical=mechanical.get(),
                paint=paint.get(),
                visual=visual.get(),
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

    def import_files():
        nonlocal result
        files = filedialog.askopenfilenames(
            parent=root,
            title="选择同一需求下的装配文件，不调用生成器",
            filetypes=[("积木装配", "*.ldr *.path *.jsonl")],
        )
        if not files:
            return
        from tkinter import simpledialog

        description = simpledialog.askstring(
            "复验已有模型",
            "可填写原始需求，用于主色与外观检查。\n留空沿用 JSONL 描述或只做机械检查。",
            parent=root,
        )
        if description is None:
            return
        try:
            result = import_arguments(
                files,
                prompt=description,
                render=RENDER[device.get()],
                mechanical=mechanical.get(),
                paint=paint.get(),
                compare=compare.get(),
                visual=visual.get(),
            )
        except ValueError as exc:
            messagebox.showwarning("检查模型文件", str(exc), parent=root)
        else:
            root.destroy()

    def refit():
        nonlocal result
        selected = filedialog.askdirectory(
            parent=root,
            title="选择原任务文件夹，复验可改装的卡扣轮或销轴轮小车",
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
        text="导入模型…",
        command=import_files,
        font=font,
        bd=0,
        bg="white",
        activebackground="#edf3fb",
        fg="#31567f",
        cursor="hand2",
    ).pack(side="left", padx=(8, 0))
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
        f"+{max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)}"
        f"+{max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 3)}"
    )
    prompt.focus_set()
    root.mainloop()
    return result


def open_folder(folder):
    page = folder / "index.html"
    os.startfile((page if page.is_file() else folder).resolve())


def main(output=Path("output/pipeline")):
    args = ask()
    if args is None:
        return 0
    folder = output / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:12])
    parsed = cli.parser().parse_args(args)
    if parsed.command == "refit":
        print("正在按原任务描述改装轮组并重新验证。原任务保持不变。")
    elif parsed.paths:
        print("正在导入已有装配并验证，不调用生成器。")
    elif parsed.generator == "builder":
        print("正在按结构化装配规则生成四轮车并进行综合验证。")
    elif parsed.generator == "guided":
        print("正在预装车型部件，并调用 BrickNet 生成其余车身。")
    elif parsed.generator == "hybrid":
        print("正在为双轴底盘生成车身并进行整车复验。")
    else:
        print("正在使用 BrickNet 自由生成并验证小车。")
    print("请保留此窗口。结束后会自动打开本次离线结果页。")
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
