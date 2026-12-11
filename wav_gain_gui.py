#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wav_gain_gui.py —— WAV 音量工具图形界面

双击 WavVolumeTool.exe（或 启动界面.bat）打开；也可以把 .wav 文件/文件夹拖到
启动脚本上，会自动加入列表。

安全默认值：不覆盖原始素材，输出同目录副本（后缀 _vol）。
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:  # 仅 Windows 有，用来试听
    import winsound
    HAS_SOUND = True
except ImportError:  # pragma: no cover
    HAS_SOUND = False

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wav_gain as wg

APP_TITLE = "WAV 音量工具 · 素材响度调整"
SUFFIX_DEFAULT = "_vol"
COLS = ("file", "format", "duration", "peak_in", "gain", "peak_out", "status")
COL_TITLES = {
    "file": "文件",
    "format": "格式",
    "duration": "时长",
    "peak_in": "原始峰值",
    "gain": "增益",
    "peak_out": "处理后",
    "status": "状态",
}
COL_WIDTH = {
    "file": 178, "format": 148, "duration": 62,
    "peak_in": 74, "gain": 62, "peak_out": 80, "status": 104,
}


def _enable_dpi() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def fmt_duration(seconds: float) -> str:
    if not seconds or seconds < 0:
        return "-"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    m, s = divmod(seconds, 60)
    return f"{int(m)}:{s:05.2f}" if m else f"{s:.2f} s"


class App:
    def __init__(self, root: tk.Tk, initial: list[str] | None = None) -> None:
        self.root = root
        self.paths: list[Path] = []
        self.reports: dict[str, wg.Report] = {}   # 分析结果缓存
        self.busy = False
        self.cancel = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self.last_out_dir: Path | None = None

        root.title(APP_TITLE)
        root.geometry("1080x730")
        root.minsize(960, 640)
        self._setup_style()
        self._build()
        if initial:
            self.add_paths(initial)

    # ------------------------------------------------------------ 样式
    def _setup_style(self) -> None:
        style = ttk.Style()
        for theme in ("vista", "winnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        family = self._chinese_font()
        self.base_font = (family, 9)
        self.bold_font = (family, 10, "bold")
        self.title_font = (family, 13, "bold")
        self.mono_font = ("Consolas", 9)
        style.configure(".", font=self.base_font)
        style.configure("TButton", padding=(8, 4))
        style.configure("Accent.TButton", font=(family, 10, "bold"))
        style.configure("Treeview", rowheight=23, font=self.base_font)
        style.configure("Treeview.Heading", font=(family, 9, "bold"))
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Ok.TLabel", foreground="#1a7f37")
        style.configure("Warn.TLabel", foreground="#b35900")
        style.configure("Err.TLabel", foreground="#c1272d")
        style.configure("Big.TLabel", font=self.bold_font)

    @staticmethod
    def _chinese_font() -> str:
        try:
            import tkinter.font as tkfont
            families = set(tkfont.families())
        except Exception:
            return "TkDefaultFont"
        for name in ("Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑", "SimHei"):
            if name in families:
                return name
        return "TkDefaultFont"

    # ------------------------------------------------------------ 构建界面
    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=(10, 8, 10, 6))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=0, minsize=336)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(0, weight=1)

        left = ttk.Frame(outer)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right = ttk.Frame(outer)
        right.grid(row=0, column=1, sticky="nsew")

        self._build_settings(left)
        self._build_presets(left)
        self._build_output(left)
        self._build_files(right)
        self._build_bottom(right)

    def _build_settings(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text=" 音量设置 ", padding=(10, 6, 10, 10))
        box.pack(fill="x")

        self.mode = tk.StringVar(value="gain")
        for i, (val, text) in enumerate((
                ("gain", "固定增益（dB）"),
                ("peak", "峰值归一化（推到指定 dBFS）"),
                ("rms", "响度归一化（RMS，整组统一音量）"),
        )):
            ttk.Radiobutton(box, text=text, value=val, variable=self.mode,
                            command=self.on_mode_change).grid(row=i, column=0, columnspan=2,
                                                             sticky="w", pady=1)

        row = ttk.Frame(box)
        row.grid(row=3, column=0, columnspan=2, sticky="we", pady=(8, 2))
        self.amount_label = ttk.Label(row, text="增益", width=10)
        self.amount_label.pack(side="left")
        self.amount = tk.DoubleVar(value=6.0)
        self.spin_amount = ttk.Spinbox(row, from_=-60, to=24, increment=0.5, width=8,
                                       textvariable=self.amount, command=self.on_option_change)
        self.spin_amount.pack(side="left")
        self.spin_amount.bind("<FocusOut>", lambda e: self.on_option_change())
        self.spin_amount.bind("<Return>", lambda e: self.on_option_change())
        self.unit_label = ttk.Label(row, text="dB", width=6)
        self.unit_label.pack(side="left")

        row2 = ttk.Frame(box)
        row2.grid(row=4, column=0, columnspan=2, sticky="we", pady=2)
        ttk.Label(row2, text="输出上限", width=10).pack(side="left")
        self.ceiling = tk.DoubleVar(value=-1.0)
        spin_ceil = ttk.Spinbox(row2, from_=-20, to=0, increment=0.5, width=8,
                                textvariable=self.ceiling, command=self.on_option_change)
        spin_ceil.pack(side="left")
        spin_ceil.bind("<FocusOut>", lambda e: self.on_option_change())
        ttk.Label(row2, text="dBFS", width=6).pack(side="left")

        row3 = ttk.Frame(box)
        row3.grid(row=5, column=0, columnspan=2, sticky="we", pady=(6, 0))
        ttk.Label(row3, text="超限处理", width=10).pack(side="left")
        self.policy_text = tk.StringVar(value="软限幅（推荐）")
        combo = ttk.Combobox(row3, textvariable=self.policy_text, width=16, state="readonly",
                             values=("软限幅（推荐）", "仅警告，允许削波", "不管，直接写"))
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda e: self.on_option_change())

        self.dither = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="16bit 以下加抖动（一般不用开）", variable=self.dither
                        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

        ttk.Label(box, text="提示：增益可负；拿不准就先点「分析」看原始峰值。",
                  style="Hint.TLabel", wraplength=300).grid(row=7, column=0, columnspan=2,
                                                            sticky="w", pady=(8, 0))

    def _build_presets(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text=" 常用预设 ", padding=(10, 4, 10, 8))
        box.pack(fill="x", pady=(10, 0))
        presets = (
            ("音效 +6 dB", "gain", 6.0),
            ("音效 +10 dB", "gain", 10.0),
            ("峰值 -1 dBFS", "peak", -1.0),
            ("整组统一 -18 dBFS", "rms", -18.0),
        )
        for i, (text, mode, value) in enumerate(presets):
            ttk.Button(box, text=text, width=15,
                       command=lambda m=mode, v=value: self.apply_preset(m, v)
                       ).grid(row=i // 2, column=i % 2, padx=2, pady=2, sticky="we")
        box.columnconfigure(0, weight=1)
        box.columnconfigure(1, weight=1)

    def apply_preset(self, mode: str, value: float) -> None:
        self.mode.set(mode)
        self.amount.set(value)
        self.on_mode_change()
        names = {"gain": "增益", "peak": "峰值", "rms": "响度"}
        self.log_write(f"预设：{names[mode]} {value:+g}")

    def start_auto(self, mode: str, value: float, out_dir: str | None = None) -> None:
        """命令行自动化：套用设置后直接开跑（供脚本/批处理调用）。"""
        self.apply_preset(mode, value)
        if out_dir:
            self.out_dir_var.set(out_dir)
            self.out_mode.set("dir")
        self.log_write("自动模式：开始处理")
        self.run()

    def _build_output(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text=" 输出方式 ", padding=(10, 6, 10, 10))
        box.pack(fill="x", pady=(10, 0))

        self.out_mode = tk.StringVar(value="copy")
        ttk.Radiobutton(box, text=f"生成副本（同目录，后缀 {SUFFIX_DEFAULT}）",
                        value="copy", variable=self.out_mode).pack(anchor="w")
        ttk.Radiobutton(box, text="直接覆盖原文件（自动留 .bak 备份）",
                        value="overwrite", variable=self.out_mode).pack(anchor="w")
        line = ttk.Frame(box)
        line.pack(anchor="w", fill="x", pady=(2, 0))
        ttk.Radiobutton(line, text="输出到", value="dir", variable=self.out_mode).pack(side="left")
        self.out_dir_var = tk.StringVar(value="")
        ttk.Entry(line, textvariable=self.out_dir_var, width=17).pack(side="left", padx=4)
        ttk.Button(line, text="…", width=3, command=self.choose_out_dir).pack(side="left")

        ttk.Label(box, text="处理后会自动校验：除音频数据外，文件其余字节必须零改动。",
                  style="Hint.TLabel", wraplength=290).pack(anchor="w", pady=(8, 0))

    def _build_files(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        ttk.Button(bar, text="添加文件", command=self.add_files).pack(side="left")
        ttk.Button(bar, text="添加文件夹", command=self.add_folder).pack(side="left", padx=4)
        ttk.Button(bar, text="移除选中", command=self.remove_selected).pack(side="left")
        ttk.Button(bar, text="清空", command=self.clear).pack(side="left", padx=4)
        self.count_label = ttk.Label(bar, text="尚未添加素材", style="Hint.TLabel")
        self.count_label.pack(side="right")

        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True, pady=(6, 0))
        self.tree = ttk.Treeview(wrap, columns=COLS, show="headings", selectmode="extended")
        for c in COLS:
            self.tree.heading(c, text=COL_TITLES[c])
            anchor = "w" if c in ("file", "format", "status") else "center"
            self.tree.column(c, width=COL_WIDTH[c], minwidth=48, anchor=anchor,
                             stretch=(c == "file"))
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="we")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.tree.tag_configure("warn", foreground="#b35900")
        self.tree.tag_configure("err", foreground="#c1272d")
        self.tree.tag_configure("done", foreground="#1a7f37")
        self.tree.bind("<Double-1>", self.on_double_click)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())

        self.log = tk.Text(parent, height=6, wrap="word", font=self.mono_font,
                           relief="flat", background="#f6f6f6", foreground="#333333")
        self.log.pack(fill="x", pady=(6, 0))
        self.log.configure(state="disabled")

    def _build_bottom(self, parent: ttk.Frame) -> None:
        bottom = ttk.Frame(parent)
        bottom.pack(fill="x", pady=(8, 0))

        self.progress = ttk.Progressbar(bottom, mode="determinate")
        self.progress.pack(side="top", fill="x")

        line = ttk.Frame(bottom)
        line.pack(fill="x", pady=(6, 0))
        self.btn_analyze = ttk.Button(line, text="分析", command=self.analyze_all, width=10)
        self.btn_analyze.pack(side="left")
        self.btn_run = ttk.Button(line, text="开始处理", style="Accent.TButton",
                                  command=self.run, width=14)
        self.btn_run.pack(side="left", padx=6)
        self.btn_cancel = ttk.Button(line, text="停止", command=self.stop, width=8, state="disabled")
        self.btn_cancel.pack(side="left")
        ttk.Button(line, text="试听原素材", command=lambda: self.preview("in"), width=12
                   ).pack(side="left", padx=(18, 0))
        ttk.Button(line, text="试听处理后", command=lambda: self.preview("out"), width=12
                   ).pack(side="left", padx=4)
        ttk.Button(line, text="打开输出目录", command=self.open_output_dir, width=13
                   ).pack(side="right")

        self.status = ttk.Label(parent, text="就绪", style="Hint.TLabel")
        self.status.pack(fill="x", pady=(4, 0))

    # ------------------------------------------------------------ 小工具
    def log_write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def current_opts(self, dry_run: bool = False) -> wg.Opts:
        mode = self.mode.get()
        try:
            amount = float(self.amount.get())
        except (tk.TclError, ValueError):
            amount = 0.0
        policy = {"软限幅（推荐）": "limit", "仅警告，允许削波": "warn", "不管，直接写": "allow"}[
            self.policy_text.get()]
        out_mode = self.out_mode.get()
        try:
            ceiling = float(self.ceiling.get())
        except (tk.TclError, ValueError):
            ceiling = -1.0
        return wg.Opts(
            mode=mode,
            amount=amount,
            ceiling_db=ceiling,
            policy=policy,
            dither=bool(self.dither.get()),
            dry_run=dry_run,
            overwrite=(out_mode == "overwrite"),
            out_dir=self.out_dir_var.get().strip() if out_mode == "dir" else None,
            suffix=SUFFIX_DEFAULT,
        )

    def on_mode_change(self) -> None:
        unit = {"gain": "dB", "peak": "dBFS", "rms": "dBFS"}[self.mode.get()]
        name = {"gain": "增益", "peak": "目标峰值", "rms": "目标响度"}[self.mode.get()]
        self.unit_label.configure(text=unit)
        self.amount_label.configure(text=name)
        self.on_option_change()

    def on_option_change(self) -> None:
        self.refresh_plans()

    def refresh_plans(self) -> None:
        """根据当前设置刷新「增益 / 处理后峰值」两列（不写盘）。"""
        try:
            opts = self.current_opts(dry_run=True)
        except Exception:
            return
        for p in self.paths:
            rep = self.reports.get(str(p))
            iid = str(p)
            if rep is None or not rep.ok or not self.tree.exists(iid):
                continue
            gain = wg.plan_gain(rep, opts)
            est = rep.peak_in_db + gain
            if est > opts.ceiling_db and opts.policy == "limit" and gain > 0:
                est = opts.ceiling_db
            self.tree.set(iid, "gain", f"{gain:+.1f} dB")
            self.tree.set(iid, "peak_out", f"{est:.1f} dBFS")

    def add_paths(self, items: list[str]) -> None:
        added = 0
        for item in items:
            p = Path(item)
            if p.is_dir():
                for f in sorted(p.rglob("*.wav")):
                    added += self._add_one(f)
            elif p.suffix.lower() == ".wav":
                added += self._add_one(p)
        if added:
            self.update_count()
            self.analyze_all()
            self.log_write(f"已加入 {added} 个素材")
        elif items:
            messagebox.showinfo("没有新增", "没找到新的 .wav 文件（重复的会跳过）。")

    def _add_one(self, p: Path) -> int:
        p = p.resolve()
        if p in self.paths:
            return 0
        self.paths.append(p)
        self.tree.insert("", "end", iid=str(p), values=(
            p.name, "", "", "", "", "", "待分析"))
        return 1

    def update_count(self) -> None:
        if not self.paths:
            self.count_label.configure(text="尚未添加素材")
            return
        total = sum(r.duration for r in self.reports.values() if r.ok)
        self.count_label.configure(text=f"共 {len(self.paths)} 个素材 · 总时长 {fmt_duration(total)}")

    def add_files(self) -> None:
        files = filedialog.askopenfilenames(
            title="选择 WAV 素材", filetypes=[("WAV 音频", "*.wav"), ("所有文件", "*.*")])
        if files:
            self.add_paths(list(files))

    def add_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择包含 .wav 的文件夹（含子目录）")
        if folder:
            self.add_paths([folder])

    def choose_out_dir(self) -> None:
        folder = filedialog.askdirectory(title="选择输出文件夹")
        if folder:
            self.out_dir_var.set(folder)
            self.out_mode.set("dir")

    def remove_selected(self) -> None:
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.paths = [p for p in self.paths if str(p) != iid]
            self.reports.pop(iid, None)
        self.update_count()

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self.reports.clear()
        self.progress["value"] = 0
        self.status.configure(text="就绪", style="Hint.TLabel")
        self.update_count()

    def selected_path(self) -> Path | None:
        sel = self.tree.selection()
        return Path(sel[0]) if sel else None

    def on_double_click(self, event) -> None:
        col = self.tree.identify_column(event.x)
        if col == f"#{COLS.index('status') + 1}":
            self.preview("out")
        else:
            self.preview("in")

    def preview(self, which: str) -> None:
        p = self.selected_path()
        if p is None:
            messagebox.showinfo("先选一个", "请先在列表里选中一个素材。")
            return
        if not HAS_SOUND:
            messagebox.showinfo("无法试听", "当前系统不支持试听。")
            return
        target = p
        if which == "out":
            rep = self.reports.get(str(p))
            if rep and rep.out_path:
                target = Path(rep.out_path)
            elif rep and not rep.ok:
                messagebox.showwarning("无法试听", rep.error)
                return
            else:
                messagebox.showinfo("还没处理", "这个素材还没有处理结果，先点「开始处理」。")
                return
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
            winsound.PlaySound(str(target), winsound.SND_FILENAME | winsound.SND_ASYNC)
            self.log_write(f"试听：{target.name}")
        except Exception as exc:
            messagebox.showwarning("试听失败", f"{exc}\n\n（浮点格式的 WAV 可能无法试听，不影响处理）")

    def open_output_dir(self) -> None:
        target = self.last_out_dir
        if target is None:
            p = self.selected_path()
            if p is not None:
                target = p.parent
        if target and target.exists():
            os.startfile(str(target))
        else:
            messagebox.showinfo("还没有输出", "先处理一次素材，再打开输出目录。")

    # ------------------------------------------------------------ 分析
    def analyze_all(self) -> None:
        if self.busy or not self.paths:
            return
        self.status.configure(text="正在分析…", style="Hint.TLabel")
        self.root.update_idletasks()
        for p in self.paths:
            iid = str(p)
            if not self.tree.exists(iid):
                continue
            rep = wg.analyze(p)
            self.reports[iid] = rep
            if rep.ok:
                status = "就绪"
                tag = ()
                if rep.clipped_in:
                    status = f"⚠ 原素材已削波({rep.clipped_in})"
                    tag = ("warn",)
                self.tree.item(iid, tags=tag)
                self.tree.set(iid, "format", rep.fmt_short or rep.fmt_text)
                self.tree.set(iid, "duration", fmt_duration(rep.duration))
                self.tree.set(iid, "peak_in", f"{rep.peak_in_db:.1f} dBFS")
                self.tree.set(iid, "status", status)
            else:
                self.tree.item(iid, tags=("err",))
                self.tree.set(iid, "status", f"✗ {rep.error}")
        self.refresh_plans()
        self.update_count()
        bad = [r for r in self.reports.values() if not r.ok]
        self.status.configure(
            text=f"分析完成：{len(self.paths)} 个素材" + (f"，{len(bad)} 个无法处理" if bad else ""),
            style="Warn.TLabel" if bad else "Hint.TLabel")

    # ------------------------------------------------------------ 处理
    def run(self) -> None:
        if self.busy:
            return
        if not self.paths:
            messagebox.showinfo("没有素材", "先添加 .wav 文件或文件夹。")
            return
        opts = self.current_opts()
        if opts.out_dir and not Path(opts.out_dir).exists():
            messagebox.showwarning("输出目录不存在", f"请先创建或重新选择：\n{opts.out_dir}")
            return
        if opts.overwrite:
            if not messagebox.askyesno(
                    "确认覆盖原文件",
                    "将直接改写原始素材（会自动留 .bak 备份）。\n\n建议先确认工具效果再覆盖。是否继续？"):
                return
        self.busy = True
        self.cancel.clear()
        self.btn_run.configure(state="disabled")
        self.btn_analyze.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.progress.configure(maximum=len(self.paths), value=0)
        self.status.configure(text="处理中…", style="Hint.TLabel")
        threading.Thread(target=self._worker, args=(list(self.paths), opts), daemon=True).start()
        self.root.after(60, self._poll)

    def _worker(self, paths: list[Path], opts: wg.Opts) -> None:
        ok = fail = 0
        for i, p in enumerate(paths, 1):
            if self.cancel.is_set():
                self.events.put(("cancelled", i - 1, len(paths)))
                return
            try:
                rep = wg.process_file(p, opts)
            except Exception:
                rep = wg.Report(path=str(p), ok=False, error=traceback.format_exc(limit=1))
            self.events.put(("row", rep, None))
            if rep.ok:
                ok += 1
            else:
                fail += 1
            self.events.put(("progress", i, len(paths)))
        self.events.put(("done", (ok, fail), len(paths)))

    def _poll(self) -> None:
        try:
            while True:
                kind, payload, extra = self.events.get_nowait()
                if kind == "row":
                    self._apply_row(payload)
                elif kind == "progress":
                    self.progress["value"] = payload
                    self.status.configure(text=f"处理中… {payload}/{extra}")
                elif kind == "cancelled":
                    self._finish()
                    self.status.configure(text=f"已停止（完成 {payload}/{extra}）", style="Warn.TLabel")
                    self.log_write("已停止")
                    return
                elif kind == "done":
                    ok, fail = payload
                    self._finish()
                    style = "Warn.TLabel" if fail else "Ok.TLabel"
                    self.status.configure(text=f"完成：成功 {ok} 个，失败 {fail} 个", style=style)
                    self.log_write(f"处理完成：成功 {ok}，失败 {fail}")
                    if fail:
                        self.log_write("失败的文件见列表「状态」列")
                    return
        except queue.Empty:
            pass
        if self.busy:
            self.root.after(60, self._poll)

    def _apply_row(self, rep: wg.Report) -> None:
        iid = rep.path
        if not self.tree.exists(iid):
            return
        self.reports[iid] = rep
        if rep.ok:
            tag = ("warn",) if rep.warnings else ("done",)
            if rep.limited:
                status = "✓ 完成（限幅）"
            elif rep.warnings:
                status = "✓ 完成（有提醒）"
            else:
                status = "✓ 完成"
            self.tree.item(iid, tags=tag)
            self.tree.set(iid, "format", rep.fmt_short or rep.fmt_text)
            self.tree.set(iid, "duration", fmt_duration(rep.duration))
            self.tree.set(iid, "peak_in", f"{rep.peak_in_db:.1f} dBFS")
            self.tree.set(iid, "gain", f"{rep.gain_db:+.1f} dB")
            self.tree.set(iid, "peak_out", f"{rep.peak_out_db:.1f} dBFS")
            self.tree.set(iid, "status", status)
            if rep.out_path:
                self.last_out_dir = Path(rep.out_path).parent
            for w in rep.warnings:
                self.log_write(f"{Path(rep.path).name}: {w}")
        else:
            self.tree.item(iid, tags=("err",))
            self.tree.set(iid, "status", f"✗ {rep.error}")
            self.log_write(f"{Path(rep.path).name}: 失败 —— {rep.error}")

    def _finish(self) -> None:
        self.busy = False
        self.btn_run.configure(state="normal")
        self.btn_analyze.configure(state="normal")
        self.btn_cancel.configure(state="disabled")

    def stop(self) -> None:
        if self.busy:
            self.cancel.set()
            self.status.configure(text="正在停止…", style="Warn.TLabel")

    def on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno("正在处理", "还有文件在处理，确定要退出吗？"):
                return
            self.cancel.set()
        self.root.destroy()


def parse_args(argv: list[str]) -> tuple[list[str], tuple[str, float, str | None] | None]:
    """把 argv 拆成 (素材路径, 自动化设置)。

    支持：--auto=peak:-1  /  --auto peak:-1  /  --out=目录
    """
    paths: list[str] = []
    auto: tuple[str, float, str | None] | None = None
    out_dir: str | None = None
    spec: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("--auto"):
            spec = arg.split("=", 1)[1] if "=" in arg else (argv[i + 1] if i + 1 < len(argv) else "")
            if "=" not in arg:
                i += 1
        elif arg.startswith("--out"):
            out_dir = arg.split("=", 1)[1] if "=" in arg else (argv[i + 1] if i + 1 < len(argv) else "")
            if "=" not in arg:
                i += 1
        elif arg.startswith("--"):
            pass  # 未知开关忽略，避免拖放时误伤
        else:
            paths.append(arg)
        i += 1
    if spec:
        mode, _, value = spec.partition(":")
        try:
            auto = (mode.strip(), float(value), out_dir)
        except ValueError:
            auto = ("gain", 6.0, out_dir)
    return paths, auto


def main() -> None:
    _enable_dpi()
    wg.fix_console_encoding()
    paths, auto = parse_args(sys.argv[1:])
    root = tk.Tk()
    app = App(root, paths)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    if auto:
        root.after(400, lambda: app.start_auto(*auto))
    root.mainloop()


if __name__ == "__main__":
    main()
