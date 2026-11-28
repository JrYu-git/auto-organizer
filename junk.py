#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
垃圾清理模块（只读扫描 + 可选清理，纯标准库）

设计原则：
1. 只清理明确知道是什么的东西：临时文件、缓存、转储、未完成下载。
2. 永远不碰用户文档、程序目录、系统文件。
3. 扫描与清理分离：先看体积，用户勾选后再动手。
4. 每一项都标注是否需要管理员权限，不需要的优先。
5. 清理后被占用的文件跳过并报告，不视为失败。
"""

import ctypes
import glob
import os
import shutil


def _dir_size(path):
    total, count = 0, 0
    if not os.path.isdir(path):
        return 0, 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat().st_size
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count


def _dir_children(path):
    try:
        with os.scandir(path) as it:
            return [e.path for e in it]
    except OSError:
        return []


def _remove_path(path):
    """删除一个文件或目录，返回 (是否成功, 释放字节数)"""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            size, _ = _dir_size(path)
            shutil.rmtree(path, ignore_errors=True)
            return (not os.path.exists(path)), size
        size = os.path.getsize(path)
        os.remove(path)
        return True, size
    except OSError:
        return False, 0


# ------------------------------------------------------------------ 项目定义
def _recycle_size():
    total = 0
    for drive in ("C:\\", "D:\\", "E:\\"):
        rb = os.path.join(drive, "$Recycle.Bin")
        if os.path.isdir(rb):
            s, _ = _dir_size(rb)
            total += s
    return total, 0


def _empty_recycle(dry_run):
    """调用系统 API 清空当前用户的回收站"""
    SHERB_NOCONFIRMATION = 0x1
    SHERB_NOPROGRESSUI = 0x2
    SHERB_NOSOUND = 0x4
    flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    if dry_run:
        return True, 0
    try:
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
        return hr == 0, 0
    except Exception:
        return False, 0


def _downloads_partial():
    """下载目录里浏览器未完成的下载"""
    root = os.path.join(os.path.expanduser("~"), "Downloads")
    pats = ("*.crdownload", "*.part", "*.download", "*.opdownload", "*.!ut")
    out = []
    if os.path.isdir(root):
        for p in pats:
            out += glob.glob(os.path.join(root, p))
    return out


def _thumb_cache():
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\Windows\Explorer")
    if not os.path.isdir(base):
        return []
    return glob.glob(os.path.join(base, "thumbcache_*.db"))


JUNK_ITEMS = [
    {
        "key": "recycle",
        "name": "回收站",
        "hint": "已删除但还占着磁盘的文件",
        "admin": False,
        "default": True,
        "kind": "recycle",
    },
    {
        "key": "user_temp",
        "name": "用户临时文件",
        "hint": "%TEMP% —— 安装/运行软件留下的临时数据",
        "admin": False,
        "default": True,
        "kind": "dir",
        "path": lambda: os.environ.get("TEMP", ""),
    },
    {
        "key": "partial",
        "name": "下载未完成文件",
        "hint": "浏览器中断的 .crdownload / .part / .tmp，下载好的会另外归档",
        "admin": False,
        "default": True,
        "kind": "files",
        "files": _downloads_partial,
    },
    {
        "key": "thumbs",
        "name": "缩略图缓存",
        "hint": "资源管理器的图片预览缓存，删掉会自动重建",
        "admin": False,
        "default": False,
        "kind": "files",
        "files": _thumb_cache,
    },
    {
        "key": "sys_temp",
        "name": "系统临时文件",
        "hint": r"C:\Windows\Temp —— 系统级临时目录",
        "admin": True,
        "default": True,
        "kind": "dir",
        "path": lambda: os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp"),
    },
    {
        "key": "win_update",
        "name": "Windows 更新缓存",
        "hint": "已安装更新的下载残留，删了不影响已装的更新",
        "admin": True,
        "default": False,
        "kind": "dir",
        "path": lambda: os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "SoftwareDistribution", "Download",
        ),
    },
    {
        "key": "dumps",
        "name": "崩溃转储文件",
        "hint": "系统蓝屏/崩溃时的内存快照，排查完就没用了",
        "admin": True,
        "default": True,
        "kind": "dir",
        "path": lambda: os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Minidump"),
    },
]


def scan_item(item):
    """返回 (字节数, 文件数)，不修改任何东西"""
    kind = item["kind"]
    try:
        if kind == "recycle":
            size, count = _recycle_size()
            return size, count
        if kind == "dir":
            path = item["path"]()
            return _dir_size(path)
        if kind == "files":
            files = item["files"]()
            total = 0
            for f in files:
                try:
                    total += os.path.getsize(f)
                except OSError:
                    pass
            return total, len(files)
    except Exception:
        pass
    return 0, 0


def scan_all():
    """返回 {key: {"size": bytes, "count": n}}"""
    return {item["key"]: dict(zip(("size", "count"), scan_item(item))) for item in JUNK_ITEMS}


def clean_item(item, dry_run=False):
    """清理单项，返回 (释放字节, 删除数, 跳过数)"""
    kind = item["kind"]
    freed, removed, skipped = 0, 0, 0

    if kind == "recycle":
        size, _ = _recycle_size()
        ok, _ = _empty_recycle(dry_run)
        return (size if ok else 0), (1 if ok else 0), (0 if ok else 1)

    if kind == "dir":
        path = item["path"]()
        for child in _dir_children(path):
            if dry_run:
                freed += (_dir_size(child)[0] if os.path.isdir(child) else os.path.getsize(child))
                removed += 1
                continue
            ok, size = _remove_path(child)
            if ok:
                freed += size
                removed += 1
            else:
                skipped += 1
        return freed, removed, skipped

    if kind == "files":
        for f in item["files"]():
            if dry_run:
                try:
                    freed += os.path.getsize(f)
                    removed += 1
                except OSError:
                    skipped += 1
                continue
            ok, size = _remove_path(f)
            if ok:
                freed += size
                removed += 1
            else:
                skipped += 1
        return freed, removed, skipped

    return freed, removed, skipped


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def human_size(n):
    """把字节数变成人话：1.2 GB / 340 MB / 12 KB"""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return "{:.0f} B".format(n)
            return "{:.1f} {}".format(n, unit)
        n /= 1024.0
    return "{:.1f} TB".format(n)
