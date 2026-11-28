#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 PyInstaller 把 gui.py 打包成单文件 exe。

用法：python build.py
产物：dist/AutoOrganizer.exe（约 10–15 MB）+ dist/config.json
"""

import os
import shutil
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(BASE, "dist")
BUILD = os.path.join(BASE, "build")
NAME = "AutoOrganizer"


def main():
    try:
        import PyInstaller.__main__  # noqa: F401
    except ImportError:
        print("没有安装 PyInstaller。先执行：python -m pip install pyinstaller")
        return 1

    t0 = time.time()
    PyInstaller.__main__.run([
        os.path.join(BASE, "gui.py"),
        "--name", NAME,
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--distpath", DIST,
        "--workpath", BUILD,
        "--specpath", BUILD,
    ])

    exe = os.path.join(DIST, NAME + ".exe")
    if not os.path.exists(exe):
        print("打包失败：找不到 {}".format(exe))
        return 1

    # 配置文件必须和 exe 放在一起（用户可编辑），不能打进 exe 里
    cfg_src = os.path.join(BASE, "config.json")
    cfg_dst = os.path.join(DIST, "config.json")
    if os.path.exists(cfg_src):
        shutil.copy(cfg_src, cfg_dst)

    # 说明文件一起放进去，方便分发
    for doc in ("README.md",):
        p = os.path.join(BASE, doc)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(DIST, doc))

    size = os.path.getsize(exe) / (1024 * 1024)
    print("\n完成，用时 {:.1f} 秒".format(time.time() - t0))
    print("  {}".format(exe))
    print("  体积 {:.1f} MB".format(size))
    print("  {}".format(cfg_dst))
    print("\n分发时把 dist 里的 exe + config.json 一起拷给别人即可。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
