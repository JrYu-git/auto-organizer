# -*- coding: utf-8 -*-
"""核心逻辑单元测试（标准库 unittest，无需安装 pytest）

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import organize  # noqa: E402


class TestClassify(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "categories": {
                "01-安装包": [".exe", ".msi"],
                "03-图片": [".jpg", ".png"],
            }
        }
        self.ext_map = organize.build_ext_map(self.profile)

    def test_known_extension(self):
        self.assertEqual(organize.classify("setup.exe", self.ext_map, "07-其他"), "01-安装包")
        self.assertEqual(organize.classify("a.JPG", self.ext_map, "07-其他"), "03-图片")

    def test_unknown_extension_falls_back(self):
        self.assertEqual(organize.classify("x.unknownext", self.ext_map, "07-其他"), "07-其他")

    def test_null_default_returns_none(self):
        self.assertIsNone(organize.classify("x.unknownext", self.ext_map, None))


class TestUniqueDestination(unittest.TestCase):
    def test_no_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                organize.unique_destination(d, "a.txt"),
                os.path.join(d, "a.txt"),
            )

    def test_adds_suffix_instead_of_overwriting(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.txt"), "w").close()
            got = organize.unique_destination(d, "a.txt")
            self.assertEqual(got, os.path.join(d, "a (2).txt"))

    def test_multiple_suffixes(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.txt", "a (2).txt"):
                open(os.path.join(d, name), "w").close()
            got = organize.unique_destination(d, "a.txt")
            self.assertEqual(got, os.path.join(d, "a (3).txt"))


class TestStub(unittest.TestCase):
    def test_make_and_detect_stub(self):
        with tempfile.TemporaryDirectory() as d:
            new_path = os.path.join(d, "real.md")
            with open(new_path, "w", encoding="utf-8") as f:
                f.write("# 原始内容\n正文\n")
            old_path = os.path.join(d, "old.md")

            self.assertTrue(organize.make_stub(old_path, new_path))
            self.assertTrue(organize.is_stub(old_path))
            self.assertFalse(organize.is_stub(new_path))

            with open(old_path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn(organize.STUB_MARKER, text)
            self.assertIn(new_path, text)      # 指路：新位置
            self.assertIn("原始内容", text)     # 附带原文

    def test_make_stub_for_binary_only_has_pointer(self):
        with tempfile.TemporaryDirectory() as d:
            new_path = os.path.join(d, "real.jpg")
            with open(new_path, "wb") as f:
                f.write(b"\xff\xd8\xff\xe0binary")
            old_path = os.path.join(d, "old.jpg")
            organize.make_stub(old_path, new_path)
            with open(old_path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn(new_path, text)


class TestScanPending(unittest.TestCase):
    def test_filters_old_and_new_files(self):
        with tempfile.TemporaryDirectory() as d:
            old_file = os.path.join(d, "old.md")
            new_file = os.path.join(d, "new.md")
            for p in (old_file, new_file):
                open(p, "w").close()
            os.utime(old_file, (0, 0))  # 时间拨到 1970，确保超过冷却期

            cfg = {
                "ignore_names": ["desktop.ini"],
                "ignore_ext": [".lnk"],
                "min_age_minutes": 3,
            }
            profile = {
                "root": d,
                "default_subdir": None,
                "categories": {"02-文档": [".md"]},
            }
            pending = organize.scan_pending(profile, cfg)
            names = [n for n, _ in pending]
            self.assertIn("old.md", names)
            self.assertNotIn("new.md", names)


if __name__ == "__main__":
    unittest.main()
