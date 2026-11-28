# -*- coding: utf-8 -*-
"""垃圾清理模块测试（标准库 unittest）

只测试纯函数与临时目录，不会碰真实的系统垃圾。
运行：python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import junk  # noqa: E402


class TestHumanSize(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(junk.human_size(0), "0 B")
        self.assertEqual(junk.human_size(512), "512 B")

    def test_units(self):
        self.assertEqual(junk.human_size(1024), "1.0 KB")
        self.assertEqual(junk.human_size(1024 * 1024), "1.0 MB")
        self.assertEqual(junk.human_size(int(2.5 * 1024 ** 3)), "2.5 GB")

    def test_none_is_safe(self):
        self.assertEqual(junk.human_size(None), "0 B")


class TestJunkItems(unittest.TestCase):
    def test_structure(self):
        self.assertGreaterEqual(len(junk.JUNK_ITEMS), 5)
        required = {"key", "name", "hint", "admin", "default", "kind"}
        keys = set()
        for item in junk.JUNK_ITEMS:
            self.assertTrue(required.issubset(item.keys()), item)
            self.assertNotIn(item["key"], keys, "key 不能重复")
            keys.add(item["key"])
            self.assertIn(item["kind"], ("recycle", "dir", "files"))

    def test_each_has_scan_result(self):
        res = junk.scan_all()
        for item in junk.JUNK_ITEMS:
            self.assertIn(item["key"], res)
            self.assertIn("size", res[item["key"]])
            self.assertIsInstance(res[item["key"]]["size"], int)


class TestCleanDirItem(unittest.TestCase):
    def test_cleans_directory_children(self):
        with tempfile.TemporaryDirectory() as root:
            inner = os.path.join(root, "sub")
            os.makedirs(inner)
            with open(os.path.join(root, "a.tmp"), "wb") as f:
                f.write(b"x" * 100)
            with open(os.path.join(inner, "b.tmp"), "wb") as f:
                f.write(b"y" * 200)

            item = {"kind": "dir", "path": lambda: root}
            freed, removed, skipped = junk.clean_item(item)

            self.assertEqual(freed, 300)
            self.assertEqual(removed, 2)
            self.assertEqual(skipped, 0)
            self.assertEqual(os.listdir(root), [])   # 目录本身保留，内容清空

    def test_dry_run_deletes_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            p = os.path.join(root, "keep.tmp")
            with open(p, "wb") as f:
                f.write(b"z" * 50)

            item = {"kind": "dir", "path": lambda: root}
            freed, removed, _ = junk.clean_item(item, dry_run=True)

            self.assertEqual(freed, 50)
            self.assertEqual(removed, 1)
            self.assertTrue(os.path.exists(p), "dry_run 不应删除文件")


class TestMissingPath(unittest.TestCase):
    def test_scan_missing_dir_is_zero(self):
        item = {"kind": "dir", "path": lambda: r"Z:\definitely\not\here"}
        size, count = junk.scan_item(item)
        self.assertEqual((size, count), (0, 0))


if __name__ == "__main__":
    unittest.main()
