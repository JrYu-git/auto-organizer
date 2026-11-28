#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动整理器 — 图形界面（tkinter，零外部依赖）

启动方式：
    python gui.py            打开界面
    python gui.py --watch    后台常驻（无界面，用于开机自启）
    python gui.py --once     命令行整理一次
"""

import contextlib
import io
import os
import queue
import subprocess
import sys
import threading
import time

import tkinter as tk
from tkinter import ttk, messagebox

import organize

APP_TITLE = "自动整理器"
WATCH_INTERVAL = 120


# ---------------------------------------------------------------- 工具函数
def startup_lnk():
    return os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs\Startup",
        "AutoOrganizer.lnk",
    )


def autostart_enabled():
    lnk = startup_lnk()
    return os.path.exists(lnk)


def set_autostart(enable):
    lnk = startup_lnk()
    if not enable:
        if os.path.exists(lnk):
            os.remove(lnk)
        return
    if getattr(sys, "frozen", False):
        target, args = sys.executable, "--watch"
    else:
        target = sys.executable
        args = '"{}" --watch'.format(os.path.join(organize.BASE_DIR, "gui.py"))
    ps = (
        "$w=New-Object -ComObject WScript.Shell;"
        "$s=$w.CreateShortcut('{lnk}');"
        "$s.TargetPath='{target}';"
        "$s.Arguments='{args}';"
        "$s.WorkingDirectory='{wd}';"
        "$s.WindowStyle=7;"
        "$s.Save()"
    ).format(lnk=lnk, target=target, args=args.replace("'", "''"), wd=organize.BASE_DIR)
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        creationflags=0x08000000,
        check=False,
    )


def human_count(n):
    return "{} 个".format(n)


# ---------------------------------------------------------------- 主窗口
class App:
    def __init__(self, root):
        self.root = root
        self.cfg = organize.load_config()
        self.log_dir = os.path.join(organize.BASE_DIR, self.cfg.get("log_dir", "logs"))
        self.q = queue.Queue()
        self.busy = False
        self.watch_thread = None
        self.watch_stop = threading.Event()

        root.title(APP_TITLE)
        root.geometry("760x620")
        root.minsize(680, 520)

        self._build_ui()
        self.refresh_status()
        self.refresh_pending()
        self.refresh_rules()
        self.refresh_logs()
        self.root.after(150, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        # 顶部状态条
        top = ttk.Frame(self.root, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text=APP_TITLE, font=("Microsoft YaHei UI", 14, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(top, textvariable=self.status_var, foreground="#666").pack(side="right")

        self.nb = ttk.Notebook(self.root, padding=(12, 4, 12, 4))
        self.nb.pack(fill="both", expand=True)

        self.tab_main = ttk.Frame(self.nb, padding=10)
        self.tab_rules = ttk.Frame(self.nb, padding=10)
        self.tab_logs = ttk.Frame(self.nb, padding=10)
        self.nb.add(self.tab_main, text="整理")
        self.nb.add(self.tab_rules, text="规则")
        self.nb.add(self.tab_logs, text="记录")

        self._build_main_tab()
        self._build_rules_tab()
        self._build_logs_tab()

        # 底部开关
        bottom = ttk.Frame(self.root, padding=(12, 6, 12, 12))
        bottom.pack(fill="x")
        self.autostart_var = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(
            bottom, text="开机自启（登录后后台常驻）",
            variable=self.autostart_var, command=self.on_toggle_autostart,
        ).pack(side="left")
        self.watch_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            bottom, text="本次常驻监控（每 2 分钟）",
            variable=self.watch_var, command=self.on_toggle_watch,
        ).pack(side="left", padx=(16, 0))

    def _build_main_tab(self):
        f = self.tab_main
        self.profile_frames = {}
        for name in self.cfg["profiles"]:
            box = ttk.LabelFrame(f, text=name, padding=8)
            box.pack(fill="x", pady=(0, 8))
            row = ttk.Frame(box)
            row.pack(fill="x")
            left = ttk.Frame(row)
            left.pack(side="left", fill="x", expand=True)
            path_var = tk.StringVar()
            info_var = tk.StringVar()
            ttk.Label(left, textvariable=path_var, foreground="#444").pack(anchor="w")
            ttk.Label(left, textvariable=info_var, foreground="#0a7").pack(anchor="w")
            ttk.Button(row, text="整理此项", command=lambda n=name: self.on_run([n])).pack(side="right")
            self.profile_frames[name] = {"path": path_var, "info": info_var}

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(2, 8))
        self.btn_preview = ttk.Button(btns, text="预览（不改文件）", command=self.on_preview)
        self.btn_preview.pack(side="left")
        self.btn_run = ttk.Button(btns, text="立即整理", command=lambda: self.on_run(None))
        self.btn_run.pack(side="left", padx=6)
        self.btn_undo = ttk.Button(btns, text="撤销上次", command=self.on_undo)
        self.btn_undo.pack(side="left")
        ttk.Button(btns, text="刷新", command=self.refresh_all_views).pack(side="left", padx=6)
        ttk.Button(btns, text="打开目录", command=self.open_folder).pack(side="right")

        out_box = ttk.LabelFrame(f, text="输出", padding=6)
        out_box.pack(fill="both", expand=True)
        self.out = tk.Text(out_box, wrap="word", height=12, font=("Consolas", 9))
        sb = ttk.Scrollbar(out_box, command=self.out.yview)
        self.out.configure(yscrollcommand=sb.set)
        self.out.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.out.configure(state="disabled")

    def _build_rules_tab(self):
        f = self.tab_rules
        ttk.Label(
            f, text="扩展名 → 归入子目录。改 config.json 生效，不用改代码。",
            foreground="#666",
        ).pack(anchor="w", pady=(0, 6))
        cols = ("profile", "ext", "dest")
        self.rule_tree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c, t, w in (("profile", "目录", 110), ("ext", "扩展名", 160), ("dest", "归入", 320)):
            self.rule_tree.heading(c, text=t)
            self.rule_tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(f, command=self.rule_tree.yview)
        self.rule_tree.configure(yscrollcommand=sb.set)
        self.rule_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        row = ttk.Frame(f)
        row.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Button(row, text="打开 config.json", command=self.open_config).pack(side="left")
        ttk.Button(row, text="重新加载配置", command=self.reload_config).pack(side="left", padx=6)

    def _build_logs_tab(self):
        f = self.tab_logs
        self.log_summary = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.log_summary, foreground="#0a7").pack(anchor="w", pady=(0, 6))
        cols = ("ts", "src", "dst")
        self.log_tree = ttk.Treeview(f, columns=cols, show="headings", height=16)
        for c, t, w in (("ts", "时间", 130), ("src", "原路径", 250), ("dst", "现在的位置", 250)):
            self.log_tree.heading(c, text=t)
            self.log_tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(f, command=self.log_tree.yview)
        self.log_tree.configure(yscrollcommand=sb.set)
        self.log_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ------------------------------------------------------------ 后台任务
    def _run_bg(self, func, label):
        if self.busy:
            messagebox.showinfo(APP_TITLE, "还有操作在进行，请稍等。")
            return
        self.busy = True
        self.set_status("{}…".format(label))

        def worker():
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    func()
            except Exception as exc:  # noqa: BLE001
                buf.write("\n[错误] {}\n".format(exc))
            self.q.put(("done", buf.getvalue()))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "done":
                    self.busy = False
                    self.append_out(payload)
                    self.set_status("就绪")
                    self.refresh_all_views()
        except queue.Empty:
            pass
        self.root.after(150, self._poll_queue)

    # ------------------------------------------------------------ 动作
    def on_preview(self):
        def work():
            total = 0
            for name, profile in self.cfg["profiles"].items():
                items = organize.scan_pending(profile, self.cfg)
                print("[{}] 待整理 {} 个".format(name, len(items)))
                for fname, sub in items[:50]:
                    print("   {:<46} -> {}".format(fname[:46], sub))
                if len(items) > 50:
                    print("   … 还有 {} 个".format(len(items) - 50))
                total += len(items)
            print("\n合计 {} 个文件会被移动（本次预览没有改动任何文件）".format(total))
        self._run_bg(work, "预览中")

    def on_run(self, names):
        def work():
            targets = names or list(self.cfg["profiles"].keys())
            for n in targets:
                organize.process_profile(n, self.cfg["profiles"][n], self.cfg, False, True)
            organize.write_index(self.log_dir, self.cfg, quiet=True)
        self._run_bg(work, "整理中")

    def on_undo(self):
        if not messagebox.askyesno(APP_TITLE, "撤销最近一次整理？文件会移回原位置。"):
            return

        def work():
            organize.do_undo(self.log_dir, 1)
            organize.write_index(self.log_dir, self.cfg, quiet=True)
        self._run_bg(work, "撤销中")

    def on_toggle_autostart(self):
        try:
            set_autostart(self.autostart_var.get())
            self.set_status("开机自启已{}".format("开启" if self.autostart_var.get() else "关闭"))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, "设置失败：{}".format(exc))
            self.autostart_var.set(autostart_enabled())

    def on_toggle_watch(self):
        if self.watch_var.get():
            self.watch_stop.clear()
            self.watch_thread = threading.Thread(target=self._watch_loop, daemon=True)
            self.watch_thread.start()
            self.set_status("常驻监控已开启")
        else:
            self.watch_stop.set()
            self.set_status("常驻监控已停止")

    def _watch_loop(self):
        while not self.watch_stop.is_set():
            try:
                for name, profile in self.cfg["profiles"].items():
                    organize.process_profile(name, profile, self.cfg, False, False)
                organize.write_index(self.log_dir, self.cfg, quiet=True)
            except Exception:  # noqa: BLE001
                pass
            self.watch_stop.wait(WATCH_INTERVAL)

    # ------------------------------------------------------------ 刷新
    def refresh_all_views(self):
        self.refresh_status()
        self.refresh_pending()
        self.refresh_logs()

    def refresh_status(self):
        autostart = "开" if autostart_enabled() else "关"
        try:
            recs = organize.read_recent_records(self.log_dir, 100000)
            total = len(recs)
            last = recs[-1]["ts"].replace("T", " ") if recs else "从未"
        except Exception:  # noqa: BLE001
            total, last = 0, "未知"
        self.set_status("累计整理 {} 个 · 最近一次 {} · 开机自启 {}".format(total, last, autostart))

    def refresh_pending(self):
        for name, profile in self.cfg["profiles"].items():
            ui = self.profile_frames.get(name)
            if not ui:
                continue
            ui["path"].set(profile["root"])
            try:
                pending = len(organize.scan_pending(profile, self.cfg))
            except Exception:  # noqa: BLE001
                pending = -1
            age = profile.get("min_age_minutes", self.cfg.get("min_age_minutes", 3))
            stub = "留指路替身" if profile.get("stub_mode", self.cfg.get("stub_mode")) == "note" else "不留替身"
            ui["info"].set(
                "待整理 {} · 冷却 {} 分钟 · {}".format(
                    "读取失败" if pending < 0 else human_count(pending), age, stub
                )
            )

    def refresh_rules(self):
        for iid in self.rule_tree.get_children():
            self.rule_tree.delete(iid)
        for name, profile in self.cfg["profiles"].items():
            for sub, exts in profile.get("categories", {}).items():
                for e in exts:
                    self.rule_tree.insert("", "end", values=(name, e, sub))

    def refresh_logs(self):
        for iid in self.log_tree.get_children():
            self.log_tree.delete(iid)
        try:
            recs = organize.read_recent_records(self.log_dir, 200)
        except Exception:  # noqa: BLE001
            recs = []
        for rec in reversed(recs):
            src = os.path.basename(rec.get("src", ""))
            dst = rec.get("dst", "")
            exists = "✓" if dst and os.path.exists(dst) else "✗"
            self.log_tree.insert(
                "", "end",
                values=((rec.get("ts") or "").replace("T", " "), src, "{} {}".format(exists, dst)),
            )
        self.log_summary.set("最近 {} 条移动记录（✓ 文件还在，✗ 已不在原位）".format(len(recs)))

    # ------------------------------------------------------------ 杂项
    def reload_config(self):
        try:
            self.cfg = organize.load_config()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, "配置读取失败：{}".format(exc))
            return
        self.refresh_rules()
        self.refresh_pending()
        self.set_status("配置已重新加载")

    def open_config(self):
        path = os.path.join(organize.BASE_DIR, "config.json")
        try:
            os.startfile(path)
        except OSError:
            messagebox.showinfo(APP_TITLE, path)

    def open_folder(self):
        try:
            os.startfile(organize.BASE_DIR)
        except OSError:
            pass

    def append_out(self, text):
        self.out.configure(state="normal")
        self.out.insert("end", text if text.endswith("\n") else text + "\n")
        self.out.see("end")
        self.out.configure(state="disabled")

    def set_status(self, text):
        self.status_var.set(text)

    def _on_close(self):
        self.watch_stop.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--watch" in argv or "--once" in argv or "--dry-run" in argv or "--undo" in argv:
        organize.main()
    else:
        main()
