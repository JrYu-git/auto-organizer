#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动整理器 — 图形界面（tkinter，零外部依赖）

python gui.py            打开界面
python gui.py --watch    后台常驻（无界面，开机自启用）
python gui.py --once     命令行整理一次
"""

import contextlib
import io
import os
import queue
import subprocess
import sys
import threading

import tkinter as tk
from tkinter import ttk, messagebox

import junk
import organize

APP_TITLE = "自动整理器"
WATCH_INTERVAL = 120

# 配色
BG = "#F4F5F9"
CARD = "#FFFFFF"
SIDEBAR = "#1E2233"
SIDEBAR_HOVER = "#2C3149"
ACCENT = "#5B5BD6"
ACCENT_LIGHT = "#EEEEFF"
TEXT = "#1F2430"
MUTED = "#7A8194"
GREEN = "#0E9F6E"
RED = "#DC2626"
BORDER = "#E3E5EE"


# ------------------------------------------------------------------ 通用
def startup_lnk():
    return os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs\Startup",
        "AutoOrganizer.lnk",
    )


def autostart_enabled():
    return os.path.exists(startup_lnk())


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


def card(parent, **kw):
    f = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, **kw)
    return f


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = organize.load_config()
        self.log_dir = os.path.join(organize.BASE_DIR, self.cfg.get("log_dir", "logs"))
        self.q = queue.Queue()
        self.busy = False
        self.watch_stop = threading.Event()
        self.junk_sizes = {}
        self.junk_checked = {}
        self.pages = {}
        self.nav_labels = {}

        root.title(APP_TITLE)
        root.geometry("980x700")
        root.minsize(880, 620)
        root.configure(bg=BG)

        self._styles()
        self._layout()
        self.show_page("organize")
        self.refresh_all()
        self.root.after(120, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -------------------------------------------------------------- 样式
    def _styles(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=("Microsoft YaHei UI", 10), background=BG, foreground=TEXT)
        st.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=30,
                     borderwidth=0, font=("Microsoft YaHei UI", 9))
        st.configure("Treeview.Heading", background="#F0F1F6", foreground=MUTED,
                     borderwidth=0, font=("Microsoft YaHei UI", 9, "bold"), padding=(6, 8))
        st.map("Treeview", background=[("selected", ACCENT_LIGHT)],
               foreground=[("selected", TEXT)])
        st.configure("Primary.TButton", background=ACCENT, foreground="white",
                     borderwidth=0, focusthickness=0, padding=(14, 8),
                     font=("Microsoft YaHei UI", 9, "bold"))
        st.map("Primary.TButton", background=[("active", "#4A4AC4"), ("disabled", "#B9BAE8")])
        st.configure("Ghost.TButton", background=CARD, foreground=TEXT, borderwidth=1,
                     padding=(12, 7), font=("Microsoft YaHei UI", 9))
        st.map("Ghost.TButton", background=[("active", "#F0F1F6")])
        st.configure("TCheckbutton", background=CARD, font=("Microsoft YaHei UI", 9))

    # -------------------------------------------------------------- 布局
    def _layout(self):
        side = tk.Frame(self.root, bg=SIDEBAR, width=186)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        tk.Label(side, text="自动整理器", bg=SIDEBAR, fg="white",
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=20, pady=(22, 4))
        tk.Label(side, text="整理 · 清理 · 归档", bg=SIDEBAR, fg="#8B90A8",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=20, pady=(0, 18))

        for key, icon, label in (
            ("organize", "🗂", "整理文件"),
            ("clean", "🧹", "清理垃圾"),
            ("rules", "⚙", "归类规则"),
            ("logs", "🕘", "移动记录"),
        ):
            row = tk.Frame(side, bg=SIDEBAR, cursor="hand2")
            row.pack(fill="x", padx=10, pady=2)
            dot = tk.Frame(row, bg=SIDEBAR, width=4)
            dot.pack(side="left", fill="y")
            lab = tk.Label(row, text="  {}  {}".format(icon, label), bg=SIDEBAR, fg="#C9CCDA",
                           font=("Microsoft YaHei UI", 10), anchor="w", padx=12, pady=10)
            lab.pack(side="left", fill="x", expand=True)
            for w in (row, lab):
                w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
                w.bind("<Enter>", lambda e, r=row, l=lab: self._nav_hover(r, l, True))
                w.bind("<Leave>", lambda e, r=row, l=lab, k=key: self._nav_hover(r, l, False, k))
            self.nav_labels[key] = (row, lab, dot)

        foot = tk.Frame(side, bg=SIDEBAR)
        foot.pack(side="bottom", fill="x", padx=20, pady=18)
        self.autostart_var = tk.BooleanVar(value=autostart_enabled())
        cb = tk.Checkbutton(foot, text="开机自启", variable=self.autostart_var,
                            command=self.on_toggle_autostart, bg=SIDEBAR, fg="#C9CCDA",
                            selectcolor="#2C3149", activebackground=SIDEBAR,
                            activeforeground="white", font=("Microsoft YaHei UI", 9),
                            borderwidth=0, highlightthickness=0)
        cb.pack(anchor="w")
        self.watch_var = tk.BooleanVar(value=False)
        cb2 = tk.Checkbutton(foot, text="常驻监控", variable=self.watch_var,
                             command=self.on_toggle_watch, bg=SIDEBAR, fg="#C9CCDA",
                             selectcolor="#2C3149", activebackground=SIDEBAR,
                             activeforeground="white", font=("Microsoft YaHei UI", 9),
                             borderwidth=0, highlightthickness=0)
        cb2.pack(anchor="w", pady=(4, 0))

        main = tk.Frame(self.root, bg=BG)
        main.pack(side="left", fill="both", expand=True)

        self.head = tk.Frame(main, bg=BG)
        self.head.pack(fill="x", padx=22, pady=(18, 8))
        self.head_title = tk.Label(self.head, text="", bg=BG, fg=TEXT,
                                   font=("Microsoft YaHei UI", 16, "bold"))
        self.head_title.pack(side="left")
        self.head_sub = tk.Label(self.head, text="", bg=BG, fg=MUTED,
                                 font=("Microsoft YaHei UI", 9))
        self.head_sub.pack(side="right", pady=(6, 0))

        self.body = tk.Frame(main, bg=BG)
        self.body.pack(fill="both", expand=True, padx=22, pady=(0, 10))

        self._build_organize()
        self._build_clean()
        self._build_rules()
        self._build_logs()

        bar = tk.Frame(main, bg=BG)
        bar.pack(fill="x", padx=22, pady=(0, 12))
        self.status = tk.Label(bar, text="就绪", bg=BG, fg=MUTED,
                               font=("Microsoft YaHei UI", 9), anchor="w")
        self.status.pack(side="left")

    def _nav_hover(self, row, lab, entering, key=""):
        selected = getattr(self, "current", "") == key
        bg = ACCENT if selected else (SIDEBAR_HOVER if entering else SIDEBAR)
        row.configure(bg=bg)
        lab.configure(bg=bg, fg="white" if (entering or selected) else "#C9CCDA")

    def show_page(self, key):
        self.current = key
        for k, (row, lab, dot) in self.nav_labels.items():
            sel = k == key
            row.configure(bg=ACCENT if sel else SIDEBAR)
            lab.configure(bg=ACCENT if sel else SIDEBAR, fg="white" if sel else "#C9CCDA")
            dot.configure(bg="white" if sel else SIDEBAR)
        titles = {
            "organize": ("整理文件", "按扩展名把下载和桌面的散落文件归位"),
            "clean": ("清理垃圾", "扫描并清理系统里能安全删除的垃圾文件"),
            "rules": ("归类规则", "扩展名 → 子目录，改 config.json 生效"),
            "logs": ("移动记录", "最近被整理过的文件去了哪里"),
        }
        t, s = titles.get(key, ("", ""))
        self.head_title.configure(text=t)
        self.head_sub.configure(text=s)
        for k, frame in self.pages.items():
            if k == key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        if key == "organize":
            self.refresh_pending()
        elif key == "logs":
            self.refresh_logs()
        elif key == "rules":
            self.refresh_rules()

    # -------------------------------------------------------------- 整理页
    def _build_organize(self):
        page = tk.Frame(self.body, bg=BG)
        self.pages["organize"] = page
        self.profile_rows = {}

        for name in self.cfg["profiles"]:
            c = card(page)
            c.pack(fill="x", pady=(0, 10))
            inner = tk.Frame(c, bg=CARD)
            inner.pack(fill="x", padx=16, pady=14)

            left = tk.Frame(inner, bg=CARD)
            left.pack(side="left", fill="x", expand=True)
            title = tk.Label(left, text=name.upper(), bg=CARD, fg=MUTED,
                             font=("Microsoft YaHei UI", 8, "bold"))
            title.pack(anchor="w")
            path_var = tk.StringVar()
            tk.Label(left, textvariable=path_var, bg=CARD, fg=TEXT,
                     font=("Consolas", 9)).pack(anchor="w", pady=(2, 4))
            info_var = tk.StringVar()
            tk.Label(left, textvariable=info_var, bg=CARD, fg=GREEN,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

            ttk.Button(inner, text="整理此项", style="Ghost.TButton",
                       command=lambda n=name: self.on_run([n])).pack(side="right")
            self.profile_rows[name] = {"path": path_var, "info": info_var}

        bar = tk.Frame(page, bg=BG)
        bar.pack(fill="x", pady=(4, 10))
        ttk.Button(bar, text="预览（不改文件）", style="Ghost.TButton",
                   command=self.on_preview).pack(side="left")
        ttk.Button(bar, text="立即整理", style="Primary.TButton",
                   command=lambda: self.on_run(None)).pack(side="left", padx=8)
        ttk.Button(bar, text="撤销上次", style="Ghost.TButton",
                   command=self.on_undo).pack(side="left")
        ttk.Button(bar, text="打开目录", style="Ghost.TButton",
                   command=lambda: self._open(organize.BASE_DIR)).pack(side="right")

        c = card(page)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="输出", bg=CARD, fg=MUTED,
                 font=("Microsoft YaHei UI", 8, "bold")).pack(anchor="w", padx=16, pady=(10, 0))
        holder = tk.Frame(c, bg=CARD)
        holder.pack(fill="both", expand=True, padx=16, pady=(6, 14))
        self.out = tk.Text(holder, wrap="word", bg="#FAFBFD", fg=TEXT, relief="flat",
                           font=("Consolas", 9), padx=10, pady=8, height=10)
        sb = ttk.Scrollbar(holder, command=self.out.yview)
        self.out.configure(yscrollcommand=sb.set)
        self.out.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.out.configure(state="disabled")

    # -------------------------------------------------------------- 清理页
    def _build_clean(self):
        page = tk.Frame(self.body, bg=BG)
        self.pages["clean"] = page

        c = card(page)
        c.pack(fill="both", expand=True)

        top = tk.Frame(c, bg=CARD)
        top.pack(fill="x", padx=16, pady=14)
        self.clean_total = tk.Label(top, text="点「开始扫描」看看能清出多少",
                                    bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold"))
        self.clean_total.pack(side="left")
        self.clean_admin = tk.Label(top, text="", bg=CARD, fg=MUTED,
                                    font=("Microsoft YaHei UI", 8))
        self.clean_admin.pack(side="left", padx=12, pady=(4, 0))
        ttk.Button(top, text="清理选中", style="Primary.TButton",
                   command=self.on_clean).pack(side="right")
        ttk.Button(top, text="开始扫描", style="Ghost.TButton",
                   command=self.on_scan).pack(side="right", padx=8)

        cols = ("sel", "name", "hint", "size")
        self.junk_tree = ttk.Treeview(c, columns=cols, show="headings", height=9)
        for col, text, width, anchor in (
            ("sel", "", 46, "center"),
            ("name", "项目", 150, "w"),
            ("hint", "说明", 420, "w"),
            ("size", "大小", 100, "e"),
        ):
            self.junk_tree.heading(col, text=text)
            self.junk_tree.column(col, width=width, anchor=anchor)
        self.junk_tree.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.junk_tree.bind("<Button-1>", self._on_junk_click)

        tip = tk.Label(
            c, bg=CARD, fg=MUTED, justify="left", font=("Microsoft YaHei UI", 8),
            text="只清理临时文件、缓存、转储和未完成下载。不碰你的文档、程序目录和系统文件。\n"
                 "标「需管理员」的项目在普通权限下会跳过被占用的文件，属正常现象。",
        )
        tip.pack(anchor="w", padx=16, pady=(0, 14))

    def _on_junk_click(self, event):
        item = self.junk_tree.identify_row(event.y)
        col = self.junk_tree.identify_column(event.x)
        if not item:
            return
        if col not in ("#1", "#2"):  # 只有点勾选列或项目名才切换
            return
        self.junk_checked[item] = not self.junk_checked.get(item, False)
        self._render_junk_row(item)

    def _render_junk_row(self, key):
        info = next((i for i in junk.JUNK_ITEMS if i["key"] == key), None)
        if not info:
            return
        mark = "☑" if self.junk_checked.get(key) else "☐"
        size, _ = self.junk_sizes.get(key, (0, 0))
        hint = info["hint"] + ("   · 需管理员" if info["admin"] else "")
        values = (mark, info["name"], hint, junk.human_size(size) if size else "—")
        if self.junk_tree.exists(key):
            self.junk_tree.item(key, values=values)
        else:
            self.junk_tree.insert("", "end", iid=key, values=values)

    def on_scan(self):
        if self.busy:
            return
        self.busy = True
        self._status("正在扫描…")

        def work():
            res = junk.scan_all()
            self.q.put(("scan", res))

        threading.Thread(target=work, daemon=True).start()

    def on_clean(self):
        keys = [k for k, v in self.junk_checked.items() if v]
        if not keys:
            messagebox.showinfo(APP_TITLE, "还没有勾选要清理的项目。")
            return
        total = sum(self.junk_sizes.get(k, (0, 0))[0] for k in keys)
        names = "、".join(i["name"] for i in junk.JUNK_ITEMS if i["key"] in keys)
        if not messagebox.askyesno(
            APP_TITLE,
            "将清理：{}\n\n预计释放：{}\n\n这些是系统垃圾，不包含你的文档。继续？".format(
                names, junk.human_size(total)),
        ):
            return
        self.busy = True
        self._status("正在清理…")

        def work():
            freed, files, skipped = 0, 0, 0
            for item in junk.JUNK_ITEMS:
                if item["key"] in keys:
                    f, r, s = junk.clean_item(item)
                    freed += f
                    files += r
                    skipped += s
            self.q.put(("clean", (freed, files, skipped)))

        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------------------- 规则页
    def _build_rules(self):
        page = tk.Frame(self.body, bg=BG)
        self.pages["rules"] = page
        c = card(page)
        c.pack(fill="both", expand=True)

        cols = ("profile", "ext", "dest")
        self.rule_tree = ttk.Treeview(c, columns=cols, show="headings")
        for col, text, width in (("profile", "目录", 130), ("ext", "扩展名", 180), ("dest", "归入", 380)):
            self.rule_tree.heading(col, text=text)
            self.rule_tree.column(col, width=width, anchor="w")
        self.rule_tree.pack(fill="both", expand=True, padx=16, pady=14)

        bar = tk.Frame(c, bg=CARD)
        bar.pack(fill="x", padx=16, pady=(0, 14))
        ttk.Button(bar, text="打开 config.json", style="Ghost.TButton",
                   command=lambda: self._open(os.path.join(organize.BASE_DIR, "config.json"))).pack(side="left")
        ttk.Button(bar, text="重新加载", style="Ghost.TButton",
                   command=self.reload_config).pack(side="left", padx=8)

    # -------------------------------------------------------------- 记录页
    def _build_logs(self):
        page = tk.Frame(self.body, bg=BG)
        self.pages["logs"] = page
        c = card(page)
        c.pack(fill="both", expand=True)

        self.log_summary = tk.Label(c, text="", bg=CARD, fg=MUTED,
                                    font=("Microsoft YaHei UI", 9), anchor="w")
        self.log_summary.pack(fill="x", padx=16, pady=(14, 6))

        cols = ("ts", "src", "dst")
        self.log_tree = ttk.Treeview(c, columns=cols, show="headings")
        for col, text, width in (("ts", "时间", 150), ("src", "原文件", 260), ("dst", "现在的位置", 400)):
            self.log_tree.heading(col, text=text)
            self.log_tree.column(col, width=width, anchor="w")
        self.log_tree.pack(fill="both", expand=True, padx=16, pady=(0, 14))

    # -------------------------------------------------------------- 后台
    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "done":
                    self.busy = False
                    self._status("就绪")
                    self.append_out(payload)
                    self.refresh_all()
                elif kind == "scan":
                    self.busy = False
                    self._apply_scan(payload)
                elif kind == "clean":
                    self.busy = False
                    freed, files, skipped = payload
                    self._status("清理完成：释放 {}，删除 {} 项，跳过 {} 项".format(
                        junk.human_size(freed), files, skipped))
                    messagebox.showinfo(
                        APP_TITLE,
                        "清理完成。\n\n释放空间：{}\n删除项目：{}\n跳过（被占用）：{}".format(
                            junk.human_size(freed), files, skipped),
                    )
                    self.on_scan()
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _apply_scan(self, res):
        self.junk_sizes = {k: (v["size"], v["count"]) for k, v in res.items()}
        total = sum(v["size"] for v in res.values())
        for item in junk.JUNK_ITEMS:
            self.junk_checked.setdefault(item["key"], item["default"])
            self._render_junk_row(item["key"])
        picked = sum(self.junk_sizes.get(k, (0, 0))[0]
                     for k, v in self.junk_checked.items() if v)
        self.clean_total.configure(text="可清理 {}".format(junk.human_size(total)))
        self.clean_admin.configure(text="已勾选 {}  ·  共 {} 项".format(
            junk.human_size(picked), len(junk.JUNK_ITEMS)))
        self._status("扫描完成，共 {} 可清理".format(junk.human_size(total)))

    def _run_bg(self, func, label):
        if self.busy:
            messagebox.showinfo(APP_TITLE, "还有操作在进行，请稍等。")
            return
        self.busy = True
        self._status("{}…".format(label))

        def worker():
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    func()
            except Exception as exc:  # noqa: BLE001
                buf.write("\n[错误] {}\n".format(exc))
            self.q.put(("done", buf.getvalue()))

        threading.Thread(target=worker, daemon=True).start()

    # -------------------------------------------------------------- 动作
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
            for n in (names or list(self.cfg["profiles"].keys())):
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
            self._status("开机自启已{}".format("开启" if self.autostart_var.get() else "关闭"))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, "设置失败：{}".format(exc))
            self.autostart_var.set(autostart_enabled())

    def on_toggle_watch(self):
        if self.watch_var.get():
            self.watch_stop.clear()
            threading.Thread(target=self._watch_loop, daemon=True).start()
            self._status("常驻监控已开启，每 2 分钟检查一次")
        else:
            self.watch_stop.set()
            self._status("常驻监控已停止")

    def _watch_loop(self):
        while not self.watch_stop.is_set():
            try:
                for name, profile in self.cfg["profiles"].items():
                    organize.process_profile(name, profile, self.cfg, False, False)
                organize.write_index(self.log_dir, self.cfg, quiet=True)
            except Exception:  # noqa: BLE001
                pass
            self.watch_stop.wait(WATCH_INTERVAL)

    # -------------------------------------------------------------- 刷新
    def refresh_all(self):
        self.refresh_pending()
        self.refresh_rules()
        self.refresh_logs()
        self._refresh_status()

    def _refresh_status(self):
        try:
            recs = organize.read_recent_records(self.log_dir, 100000)
            total = len(recs)
            last = recs[-1]["ts"].replace("T", " ") if recs else "从未"
        except Exception:  # noqa: BLE001
            total, last = 0, "未知"
        self._status("累计整理 {} 个文件 · 最近一次 {} · 开机自启 {}".format(
            total, last, "开" if autostart_enabled() else "关"))

    def refresh_pending(self):
        for name, profile in self.cfg["profiles"].items():
            row = self.profile_rows.get(name)
            if not row:
                continue
            row["path"].set(profile["root"])
            try:
                n = len(organize.scan_pending(profile, self.cfg))
            except Exception:  # noqa: BLE001
                n = -1
            age = profile.get("min_age_minutes", self.cfg.get("min_age_minutes", 3))
            row["info"].set("待整理 {} 个   ·   冷却 {} 分钟".format(
                "读取失败" if n < 0 else n, age))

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
            dst = rec.get("dst", "")
            mark = "✓" if dst and os.path.exists(dst) else "✗"
            self.log_tree.insert(
                "", "end",
                values=((rec.get("ts") or "").replace("T", " "),
                        os.path.basename(rec.get("src", "")), "{} {}".format(mark, dst)),
            )
        self.log_summary.configure(text="最近 {} 条移动（✓ 文件还在，✗ 已不在原位）".format(len(recs)))

    # -------------------------------------------------------------- 杂项
    def reload_config(self):
        try:
            self.cfg = organize.load_config()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, "配置读取失败：{}".format(exc))
            return
        self.refresh_rules()
        self.refresh_pending()
        self._status("配置已重新加载")

    def _open(self, path):
        try:
            os.startfile(path)
        except OSError:
            messagebox.showinfo(APP_TITLE, path)

    def append_out(self, text):
        self.out.configure(state="normal")
        self.out.insert("end", text if text.endswith("\n") else text + "\n")
        self.out.see("end")
        self.out.configure(state="disabled")

    def _status(self, text):
        self.status.configure(text=text)

    def _on_close(self):
        self.watch_stop.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    argv = sys.argv[1:]
    if any(a in argv for a in ("--watch", "--once", "--dry-run", "--undo", "--find", "--stats", "--index")):
        organize.main()
    else:
        main()
