#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动整理 Downloads / 桌面的文件（纯标准库，无需 pip 安装任何东西）

用法：
    python organize.py --dry-run          # 只看会怎么动，不改任何文件
    python organize.py --once             # 执行一次
    python organize.py --watch            # 常驻，按间隔反复整理
    python organize.py --undo             # 撤销最近一次整理
    python organize.py --undo 3           # 撤销最近 3 次
    python organize.py --stats            # 看历史统计

设计原则：
    1. 只移动，永不删除。
    2. 只处理根目录下的普通文件，不进子目录、不动文件夹。
    3. 跳过快捷方式、隐藏/系统文件、未下载完的临时文件。
    4. 太新的文件不动（防止抓到正在下载的东西）。
    5. 每次移动都写进 JSONL 日志，可完整撤销。
"""

import argparse
import datetime
import fnmatch
import json
import os
import shutil
import sys
import time

# Windows 控制台中文输出兜底
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# PyInstaller 打包后 __file__ 指向临时解压目录，必须改用 exe 所在目录
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4

# 指路替身的标记，用于识别和清理
STUB_MARKER = "<!-- AUTO-ORGANIZER-STUB"
# 这些扩展名会把原文内容一起写进替身，方便直接使用
TEXT_EXT = {
    ".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".ini", ".log",
    ".html", ".js", ".py", ".css", ".xml", ".ts", ".tsx", ".jsx",
}

IMAGE_EXT = [".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".ico", ".tif", ".tiff"]
VIDEO_EXT = [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v"]
AUDIO_EXT = [".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"]
DOC_EXT = [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv", ".json", ".log"]
INSTALLER_EXT = [".exe", ".msi", ".msix", ".appx", ".apk", ".jar"]
ARCHIVE_EXT = [".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".iso", ".cab"]
PARTIAL_EXT = [".crdownload", ".part", ".tmp", ".download", ".opdownload", ".!ut"]


def scan_pending(profile, cfg):
    """只扫描不移动，返回 [(文件名, 目标子目录)]，供界面显示待整理数量"""
    root = profile["root"]
    ext_map = build_ext_map(profile)
    default_subdir = profile.get("default_subdir")
    ignore_names = {n.lower() for n in cfg.get("ignore_names", [])}
    ignore_ext = {e.lower() for e in cfg.get("ignore_ext", [])}
    exclude_globs = [g.lower() for g in profile.get("exclude_globs", [])]
    min_age = profile.get("min_age_minutes", cfg.get("min_age_minutes", 3)) * 60

    out = []
    if not os.path.isdir(root):
        return out
    now = time.time()
    for entry in os.scandir(root):
        if not entry.is_file(follow_symlinks=False):
            continue
        fname = entry.name
        ext = os.path.splitext(fname)[1].lower()
        if fname.lower() in ignore_names:
            continue
        if ext in ignore_ext:
            continue
        if exclude_globs and any(fnmatch.fnmatch(fname.lower(), g) for g in exclude_globs):
            continue
        if is_hidden_or_system(entry.path):
            continue
        sub = classify(fname, ext_map, default_subdir)
        if not sub:
            continue
        try:
            if now - entry.stat().st_mtime < min_age:
                continue
        except OSError:
            continue
        out.append((fname, sub))
    return out


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def is_hidden_or_system(path):
    try:
        attrs = os.stat(path).st_file_attributes
    except OSError:
        return False
    return bool(attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def unique_destination(dest_dir, filename):
    """目标已存在时，加 (2)(3)… 后缀，绝不覆盖"""
    candidate = os.path.join(dest_dir, filename)
    if not os.path.exists(candidate):
        return candidate
    stem, ext = os.path.splitext(filename)
    n = 2
    while True:
        candidate = os.path.join(dest_dir, f"{stem} ({n}){ext}")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def make_stub(old_path, new_path):
    """
    在旧路径留一个「指路替身」文件。
    agent 按旧路径读取不会报错，读到的是搬家说明 + 原文内容（文本类文件）。
    替身是一个独立的小文件，所以可以单独设隐藏属性，不会影响归档里那份。
    """
    ext = os.path.splitext(old_path)[1].lower()
    body = [
        STUB_MARKER + " 这个文件已被自动整理器移动 -->",
        "",
        "# 文件已移动",
        "",
        f"> 原路径：{old_path}",
        f"> **新位置：{new_path}**",
        ">",
        "> 如果你在找这个文件的内容，去上面的「新位置」读。",
        "",
    ]
    if ext in TEXT_EXT:
        try:
            with open(new_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(65536)
            body += ["---", "", "## 原文内容（前 64 KB，方便直接使用）", "", content]
        except OSError:
            pass
    try:
        with open(old_path, "w", encoding="utf-8") as f:
            f.write("\n".join(body))
    except OSError:
        return False
    try:
        import ctypes
        FILE_ATTRIBUTE_HIDDEN = 0x2
        INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
        attrs = ctypes.windll.kernel32.GetFileAttributesW(old_path)
        if attrs != INVALID_FILE_ATTRIBUTES and not (attrs & FILE_ATTRIBUTE_HIDDEN):
            ctypes.windll.kernel32.SetFileAttributesW(old_path, attrs | FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass
    return True


def is_stub(path):
    """判断某个文件是不是自动整理器留下的指路替身"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(len(STUB_MARKER)) == STUB_MARKER
    except OSError:
        return False


def purge_old_stubs(root, max_age_days, dry_run=False):
    """
    清理过期的隐藏替身。
    判定：隐藏属性 + 硬链接数 > 1（说明还有另一个名字指向它）+ 创建时间超过 max_age_days。
    """
    if not os.path.isdir(root) or not max_age_days or max_age_days <= 0:
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for entry in os.scandir(root):
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat()
            if not (st.st_file_attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM)):
                continue
            if st.st_ctime > cutoff:
                continue  # 创建时间还不够久（Windows 上 st_ctime 是创建时间）
            if not is_stub(entry.path):
                continue  # 不是我们留的替身，别碰
            if not dry_run:
                os.remove(entry.path)
            removed += 1
        except OSError:
            continue
    return removed


def build_ext_map(profile):
    """把 config 里的 categories 展开成 ext -> 子目录 的映射"""
    ext_map = {}
    for subdir, exts in profile.get("categories", {}).items():
        for e in exts:
            ext_map[e.lower()] = subdir
    return ext_map


def classify(filename, ext_map, default_subdir):
    ext = os.path.splitext(filename)[1].lower()
    return ext_map.get(ext, default_subdir)


def log_path(log_dir, when=None):
    when = when or datetime.datetime.now()
    return os.path.join(log_dir, when.strftime("%Y-%m-%d") + ".jsonl")


def append_log(log_dir, record):
    os.makedirs(log_dir, exist_ok=True)
    with open(log_path(log_dir), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def process_profile(name, profile, cfg, dry_run, verbose):
    """处理一个目录，返回 (moved, skipped, errors)"""
    root = profile["root"]
    dest_base = profile.get("dest_base") or root
    ext_map = build_ext_map(profile)
    default_subdir = profile.get("default_subdir")
    ignore_names = {n.lower() for n in cfg.get("ignore_names", [])}
    ignore_ext = {e.lower() for e in cfg.get("ignore_ext", [])}
    min_age = profile.get("min_age_minutes", cfg.get("min_age_minutes", 3)) * 60
    stub_mode = profile.get("stub_mode", cfg.get("stub_mode", "none"))
    exclude_globs = [g.lower() for g in profile.get("exclude_globs", [])]
    log_dir = os.path.join(BASE_DIR, cfg.get("log_dir", "logs"))

    moved, skipped, errors = 0, 0, 0
    now = time.time()

    if not os.path.isdir(root):
        print(f"[{name}] 目录不存在，跳过: {root}")
        return 0, 0, 0

    stub_max_age = profile.get("stub_max_age_days", cfg.get("stub_max_age_days", 90))
    purged = purge_old_stubs(root, stub_max_age, dry_run)
    if purged and verbose:
        print(f"[{name}] 清理过期隐藏替身 {purged} 个")

    try:
        entries = list(os.scandir(root))
    except OSError as e:
        print(f"[{name}] 无法读取目录: {e}")
        return 0, 0, 0

    for entry in entries:
        if not entry.is_file(follow_symlinks=False):
            continue  # 只处理文件，不动文件夹

        fname = entry.name
        ext = os.path.splitext(fname)[1].lower()

        if fname.lower() in ignore_names:
            continue
        if ext in ignore_ext:  # 快捷方式、临时下载等
            continue
        if exclude_globs and any(fnmatch.fnmatch(fname.lower(), g) for g in exclude_globs):
            skipped += 1
            continue  # 命中排除模式（项目包、工作区文件等）
        if is_hidden_or_system(entry.path):
            continue

        target_subdir = classify(fname, ext_map, default_subdir)
        if not target_subdir:
            skipped += 1
            continue

        try:
            age = now - entry.stat().st_mtime
        except OSError:
            skipped += 1
            continue
        if age < min_age:
            skipped += 1  # 刚出现的文件先不动
            continue

        dest_dir = os.path.join(dest_base, target_subdir)
        final_path = unique_destination(dest_dir, fname)

        if dry_run:
            print(f"  [计划] {fname}  ->  {target_subdir}\\")
            moved += 1
            continue

        try:
            os.makedirs(dest_dir, exist_ok=True)
            shutil.move(entry.path, final_path)
            append_log(log_dir, {
                "ts": datetime.datetime.now().isoformat(timespec="seconds"),
                "profile": name,
                "src": entry.path,
                "dst": final_path,
            })
            moved += 1
            if verbose:
                stub_tag = ""
                if stub_mode == "note" and make_stub(entry.path, final_path):
                    stub_tag = "  (旧路径已留指路替身)"
                print(f"  [移动] {fname}  ->  {target_subdir}\\{stub_tag}")
            elif stub_mode == "note":
                make_stub(entry.path, final_path)
        except OSError as e:
            errors += 1
            print(f"  [失败] {fname}: {e}")

    return moved, skipped, errors


def do_undo(log_dir, times):
    """从最近往前，撤销指定次数整理"""
    files = sorted(
        [f for f in os.listdir(log_dir) if f.endswith(".jsonl")],
        reverse=True,
    ) if os.path.isdir(log_dir) else []
    if not files:
        print("没有找到整理日志，无法撤销。")
        return

    records = []
    for f in files:
        with open(os.path.join(log_dir, f), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        if len(records) >= times:
            break

    batch = records[-times:]
    restored = 0
    for rec in reversed(batch):
        src, dst = rec.get("src"), rec.get("dst")
        if not src or not dst:
            continue
        if not os.path.exists(dst):
            print(f"  [跳过] 已不在原位置: {os.path.basename(dst)}")
            continue
        if os.path.exists(src):
            if is_stub(src):
                try:
                    os.remove(src)   # 删掉指路替身，再把真文件搬回原位
                except OSError:
                    pass
            else:
                print(f"  [跳过] 原位置已被占用: {src}")
                continue
        try:
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(dst, src)
            restored += 1
        except OSError as e:
            print(f"  [失败] {e}")
    print(f"已撤销 {restored} 个文件。")


def read_recent_records(log_dir, limit):
    """按时间顺序取最近 limit 条移动记录"""
    if not os.path.isdir(log_dir):
        return []
    files = sorted((f for f in os.listdir(log_dir) if f.endswith(".jsonl")), reverse=True)
    recs = []
    for f in files:
        with open(os.path.join(log_dir, f), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    recs.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        if len(recs) >= limit:
            break
    return recs[-limit:]


def write_index(log_dir, cfg, quiet=False):
    """
    在桌面留一份「搬家记录」。
    作用：agent 按旧路径读文件失败时，桌面上这个文件能告诉它新路径。
    同时输出 .md（给人/给 agent 读）和 .json（给程序查）。
    """
    md_path = cfg.get("index_md")
    json_path = cfg.get("index_json")
    limit = cfg.get("index_limit", 200)
    if not md_path:
        return
    recs = read_recent_records(log_dir, limit)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    lines = [
        "# 文件搬家记录",
        "",
        f"> 最后更新：{now}",
        ">",
        "> 如果你要读的文件不在原来的路径，很可能是被自动整理器挪走了。",
        "> 在下面这张表里搜文件名，就能看到它现在在哪。",
        ">",
        "> 也可以用命令行查：`python D:\\Tools\\auto-organizer\\organize.py --find 文件名`",
        "",
    ]
    if not recs:
        lines.append("（还没有任何整理记录）")
    else:
        lines.append(f"最近 {len(recs)} 条移动：")
        lines.append("")
        lines.append("| 时间 | 原路径 | 现在的位置 | 状态 |")
        lines.append("|---|---|---|---|")
        for r in reversed(recs):
            dst = r.get("dst", "")
            state = "在" if dst and os.path.exists(dst) else "已不在"
            ts = (r.get("ts") or "").replace("T", " ")
            lines.append(f"| {ts} | {r.get('src', '')} | {dst} | {state} |")

    os.makedirs(os.path.dirname(md_path), exist_ok=True)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    if json_path:
        payload = {
            "generated": now,
            "count": len(recs),
            "moves": [
                {
                    "ts": r.get("ts"),
                    "src": r.get("src"),
                    "dst": r.get("dst"),
                    "exists": bool(r.get("dst")) and os.path.exists(r["dst"]),
                }
                for r in recs
            ],
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    if not quiet:
        print(f"搬家记录已更新: {md_path}")


def do_find(log_dir, query):
    """在整理日志里查某个文件被移到哪去了"""
    if not os.path.isdir(log_dir):
        print("还没有整理记录。")
        return
    q = query.lower()
    hits = []
    for f in sorted(os.listdir(log_dir)):
        if not f.endswith(".jsonl"):
            continue
        with open(os.path.join(log_dir, f), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if q in os.path.basename(rec.get("src", "")).lower():
                    hits.append(rec)
    if not hits:
        print(f"日志里没找到包含「{query}」的记录。")
        return
    print(f"找到 {len(hits)} 条记录：")
    for rec in hits:
        dst = rec.get("dst", "")
        state = "存在" if os.path.exists(dst) else "已被移动/删除"
        print(f"  {rec.get('ts','')}  {os.path.basename(rec.get('src',''))}")
        print(f"      -> {dst}   [{state}]")


def do_stats(log_dir):
    if not os.path.isdir(log_dir):
        print("还没有整理记录。")
        return
    files = sorted(f for f in os.listdir(log_dir) if f.endswith(".jsonl"))
    total = 0
    by_profile = {}
    for f in files:
        with open(os.path.join(log_dir, f), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                total += 1
                p = rec.get("profile", "?")
                by_profile[p] = by_profile.get(p, 0) + 1
    print(f"累计整理 {total} 个文件，涉及 {len(files)} 天")
    for k, v in by_profile.items():
        print(f"  {k}: {v}")


def main():
    ap = argparse.ArgumentParser(description="自动整理 Downloads / 桌面文件")
    ap.add_argument("--dry-run", action="store_true", help="只预览，不实际移动")
    ap.add_argument("--once", action="store_true", help="执行一次后退出（默认）")
    ap.add_argument("--watch", action="store_true", help="常驻循环整理")
    ap.add_argument("--undo", nargs="?", const=1, type=int, metavar="N", help="撤销最近 N 次整理")
    ap.add_argument("--stats", action="store_true", help="查看历史统计")
    ap.add_argument("--find", metavar="文件名", help="查某个文件被整理到哪了")
    ap.add_argument("--index", action="store_true", help="重新生成桌面的搬家记录文件")
    ap.add_argument("--profile", default="all", choices=["all", "downloads", "desktop"], help="只处理某个目录")
    ap.add_argument("--interval", type=int, default=None, help="watch 模式的间隔秒数")
    ap.add_argument("--verbose", "-v", action="store_true", help="打印每个移动")
    args = ap.parse_args()

    cfg = load_config()
    log_dir = os.path.join(BASE_DIR, cfg.get("log_dir", "logs"))

    if args.stats:
        do_stats(log_dir)
        return
    if args.find:
        do_find(log_dir, args.find)
        return
    if args.undo is not None:
        do_undo(log_dir, max(1, args.undo))
        write_index(log_dir, cfg)
        return
    if args.index:
        write_index(log_dir, cfg)
        return

    profiles = cfg["profiles"]
    names = list(profiles.keys()) if args.profile == "all" else [args.profile]
    interval = args.interval or cfg.get("watch_interval_seconds", 120)

    if args.watch:
        print(f"常驻整理已启动，每 {interval} 秒检查一次。Ctrl+C 退出。")
        try:
            while True:
                changed = 0
                for n in names:
                    m, s, e = process_profile(n, profiles[n], cfg, False, args.verbose)
                    if m:
                        stamp = datetime.datetime.now().strftime("%H:%M:%S")
                        print(f"[{stamp}] {n}: 整理 {m} 个文件")
                        changed += m
                if changed:
                    write_index(log_dir, cfg, quiet=True)
                time.sleep(interval)
        except KeyboardInterrupt:
            print("\n已停止。")
        return

    total_moved = 0
    for n in names:
        m, s, e = process_profile(n, profiles[n], cfg, args.dry_run, True)
        tag = "预览" if args.dry_run else "完成"
        print(f"[{n}] {tag}：移动 {m} / 跳过 {s} / 失败 {e}")
        total_moved += m
    if args.dry_run:
        print(f"\n以上为预览，共 {total_moved} 个文件会被移动。去掉 --dry-run 才会真正执行。")
    elif total_moved:
        write_index(log_dir, cfg)


if __name__ == "__main__":
    main()
