# 自动整理器 · Auto Organizer

一个 Windows 桌面小工具：自动把 **下载文件夹** 和 **桌面** 上散落的文件，按扩展名归进分类目录。

纯 Python 标准库实现，零依赖、不联网、**只移动不删除**、每次移动都可撤销。带图形界面，也可以打包成单个 exe 分发。

![界面截图](docs/screenshot.png)

![清理垃圾](docs/screenshot-clean.png)

```
下载\  ✔ 安装包  ✔ 压缩包  ✔ 图片  ✔ 文档  ✔ 音视频  ✔ 其他
桌面\  ✔ 图片    ✔ 视频    ✔ 音乐  ✔ 文档    其余原地不动
```

---

## 特性

| | |
|---|---|
| **规则驱动** | 所有归类规则写在 `config.json`，改配置不用改代码 |
| **顺带清垃圾** | 回收站、临时文件、缩略图缓存、转储、未完成下载，先扫描后勾选 |
| **只移动，不删除** | 整理文件时目标重名自动加 ` (2)`，永不覆盖 |
| **可完整撤销** | 每次移动写 JSONL 日志，`--undo` 精确回滚 |
| **指路替身** | 文件被搬走后，旧路径留一个隐藏小文件，写着新位置 + 原文内容。按旧路径读取不会报错 |
| **搬家记录** | 桌面自动维护 `_最近整理.md`，随时能查文件去哪了 |
| **不碰文件夹** | 只处理根目录下的普通文件，文件夹、快捷方式一律不动 |
| **冷却期** | 下载 3 分钟、桌面 24 小时，避免抓到正在写入的文件 |
| **零依赖** | 只用标准库，Python 3.9+ 即可 |

---

## 快速开始

### 方式一：直接用 exe

到 [Releases](../../releases) 下载，解压后运行 `AutoOrganizer.exe`。
`config.json` 必须和 exe 放在同一目录（它是你的配置）。

### 方式二：源码运行

```powershell
python gui.py            # 图形界面
python gui.py --watch    # 后台常驻（无界面）
python organize.py --once
```

### 方式三：自己打包

```powershell
python -m pip install pyinstaller
python build.py
# 产物：dist/AutoOrganizer.exe + dist/config.json
```

---

## 界面

左侧是导航，右侧是内容，共四页：

- **整理文件** — 两个目录的待整理数量、预览、立即整理、撤销上次
- **清理垃圾** — 扫描系统垃圾，勾选后清理（见下）
- **归类规则** — 当前所有「扩展名 → 子目录」映射
- **移动记录** — 最近的移动历史（✓ 表示文件还在，✗ 表示已不在原位）

底部两个开关：开机自启、常驻监控。

## 清理垃圾

「清理垃圾」页扫描 7 类可以安全删除的东西，**先看体积，勾选后再清**：

| 项目 | 是什么 | 需管理员 |
|---|---|---|
| 回收站 | 已删除但还占着磁盘的文件 | 否 |
| 用户临时文件 | `%TEMP%` —— 安装/运行软件留下的临时数据 | 否 |
| 下载未完成文件 | 浏览器中断的 `.crdownload` / `.part` / `.tmp` | 否 |
| 缩略图缓存 | 资源管理器的图片预览缓存，删了会自动重建 | 否 |
| 系统临时文件 | `C:\Windows\Temp` | 是 |
| Windows 更新缓存 | 已安装更新的下载残留 | 是 |
| 崩溃转储文件 | 蓝屏/崩溃时的内存快照 | 是 |

**不碰**：你的文档、程序目录、系统文件、`WinSxS`。

标「需管理员」的项目在普通权限下会跳过被占用的文件——**跳过不是失败**，重启后再清一次通常就能删掉。

## 命令行

```powershell
python organize.py --dry-run            # 预览，不改任何文件
python organize.py --once               # 执行一次
python organize.py --watch              # 常驻，每 2 分钟一轮
python organize.py --undo               # 撤销最近一次
python organize.py --undo 3             # 撤销最近三次
python organize.py --find 文件名         # 查某个文件被移到哪了
python organize.py --stats              # 历史统计
python organize.py --profile desktop    # 只处理桌面
python organize.py --index              # 重新生成搬家记录
```

---

## 配置

```json
{
  "stub_mode": "note",
  "profiles": {
    "downloads": {
      "root": "C:\\Users\\你\\Downloads",
      "min_age_minutes": 3,
      "default_subdir": "07-其他",
      "categories": {
        "01-安装包": [".exe", ".msi", ".apk"],
        "02-压缩包": [".zip", ".rar", ".7z"]
      }
    },
    "desktop": {
      "root": "C:\\Users\\你\\Desktop",
      "min_age_minutes": 1440,
      "default_subdir": null,
      "exclude_globs": ["project-*", "*-bundle*"],
      "categories": {
        "03-图片": [".jpg", ".png", ".webp"]
      }
    }
  }
}
```

几个关键字段：

| 字段 | 说明 |
|---|---|
| `min_age_minutes` | 文件要放够多久才会被整理。桌面默认 1440（一天） |
| `default_subdir` | 认不出的扩展名丢哪。设 `null` 表示原地不动 |
| `exclude_globs` | 命中这些通配模式的文件永不移动，比如项目包 |
| `stub_mode` | `"note"` 留指路替身，`"none"` 不留 |
| `stub_max_age_days` | 替身超过多少天自动清理（默认 90） |

---

## 文件被移走了怎么办

三层找回机制：

1. **按旧路径直接读** → 读到的是「搬家说明 + 原文内容」，里面写着新位置
2. **看桌面 `_最近整理.md`** → 最近 200 条移动记录，表格形式
3. **命令行查** → `python organize.py --find 文件名`

要恢复原状：`python organize.py --undo`。

---

## 安全设计

1. 只移动，永不删除
2. 不碰文件夹和快捷方式
3. 跳过隐藏/系统文件、浏览器未完成下载
4. 冷却期内不动（防止抓到半个文件）
5. 全量日志可回滚

---

## 测试

```powershell
python -m unittest discover -s tests -v
```

9 项用例，覆盖归类映射、重名冲突、指路替身、冷却期过滤。

---

## 许可

MIT
