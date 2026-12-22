"""Small Windows form for starting a normal, local BrickNet pipeline task."""

import os
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from pipeline import cli

EXAMPLE = "A small red car with four black wheels mounted on axles."
RENDER = {"显卡 GPU": "gpu", "处理器 CPU": "cpu", "不渲染": "off"}
MAX_ATTEMPTS = 999


def arguments(prompt, *, count="2", rollbacks="1", resamples="1", compare=True, render="gpu"):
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
    if compare:
        args.append("--compare")
    if render != "off":
        args.extend(["--render", "--render-device", render])
    return args


def ask():
    import tkinter as tk
    from tkinter import messagebox, ttk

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
        height=3,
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
            ("count", "首批候选", 2),
            ("rollbacks", "最多回滚", 1),
            ("resamples", "最多补采样", 1),
        )
    ):
        tk.Label(options, text=label, bg="white", font=font).grid(row=0, column=2 * i, sticky="w")
        spin = ttk.Spinbox(options, from_=int(key == "count"), to=MAX_ATTEMPTS, width=4, font=font)
        spin.set(initial)
        spin.grid(row=0, column=2 * i + 1, sticky="w", padx=(6, 0))
        options.columnconfigure(2 * i + 1, weight=1)
        numbers[key] = spin
    tk.Label(options, text="高清渲染", bg="white", font=font).grid(row=1, column=0, pady=12)
    device = ttk.Combobox(options, values=list(RENDER), state="readonly", font=font, width=12)
    device.current(0)
    device.grid(row=1, column=1, columnspan=2, sticky="w", padx=(6, 0))
    compare = tk.BooleanVar(value=True)
    tk.Checkbutton(
        options, text="生成修复对比页", variable=compare, font=font, bg="white", activebackground="white"
    ).grid(row=1, column=3, columnspan=3, sticky="w")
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
                **{k: v.get() for k, v in numbers.items()},
            )
        except ValueError as exc:
            messagebox.showwarning("检查输入", str(exc), parent=root)
        else:
            root.destroy()
        return "break"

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
    print("正在生成和验证小车，请保留此窗口。结束后会自动打开结果目录。")
    print("只有合格的小车才会输出成品。可在 README.md 查看结果和原因。")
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
