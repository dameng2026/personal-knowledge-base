"""知识新增时文件冲突、原文保留和写失败一致性。只使用临时目录。"""
import os
import secrets
os.environ.update(DA_LOGIN_USER="tester", DA_LOGIN_PASSWORD=secrets.token_hex(), DA_DOMAIN="personal")
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_root = tempfile.TemporaryDirectory(prefix="kb-add-", ignore_cleanup_errors=True)
os.environ.update(DA_DATA_DIR=_root.name, DA_DOMAIN="personal")

import config
from app.knowledge import KnowledgeBase


class AddIntegrityTests(unittest.TestCase):
    def setUp(self):
        space = Path(tempfile.mkdtemp(dir=_root.name))
        for name, path in (("KNOWLEDGE_BASE_DIR", space), ("INDEX_FILE", space / "index.json")):
            override = patch.object(config, name, path)
            override.start()
            self.addCleanup(override.stop)
        self.kb = KnowledgeBase()

    def test_same_day_and_sanitized_collisions(self):
        def add(i):
            return self.kb.add(f"方案 {i}", title=("运营/计划", "运营:计划")[i % 2])
        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(add, range(8)))
        self.assertEqual(len({item["file"] for item in items}), 8)
        loaded = KnowledgeBase()
        self.assertEqual(loaded.scan()["total"], 8)
        self.assertTrue(loaded.audit_consistency()["ok"])
        for item in items:
            self.assertEqual(loaded.get(item["id"])["content"], item["content"])

    def test_preexisting_unindexed_file(self):
        item = self.kb.add("旧原文", title="第三周")
        original = self.kb.root / item["file"]
        before = original.read_bytes()
        # 模拟尚未纳入索引的同名 Markdown。
        self.kb._index.clear()
        other = self.kb.add("新原文", title="第三周")
        self.assertEqual(original.read_bytes(), before)
        self.assertNotEqual(item["file"], other["file"])
        self.assertEqual(self.kb.scan()["total"], 2)

    def test_version_like_title_survives_scan(self):
        item = self.kb.add("内容", title="草稿.v20270101")
        self.assertEqual(self.kb.scan()["total"], 1)
        self.assertEqual(self.kb.get(item["id"])["title"], "草稿.v20270101")

    def test_preserve_body(self):
        raw = "第一段  \r\n相同\r\n相同\r\n\r\n\r\n    - 原排版\r\n---\r\n第二段"
        expected = raw.replace("\r\n", "\n")
        item = self.kb.add(raw, title="草稿", preserve_content=True)
        self.assertEqual(item["content"], expected)
        loaded = KnowledgeBase()
        loaded.scan()
        self.assertEqual(loaded.get(item["id"])["content"], expected)
        cleaned = loaded.add("相同\n相同\n\n\n下一段")
        self.assertEqual(cleaned["content"], "相同\n\n下一段")

    def test_failed_index_write_does_not_publish_markdown(self):
        first = self.kb.add("先前正文", title="主题")
        before = config.INDEX_FILE.read_bytes()
        with patch("app.knowledge.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.kb.add("未完成正文", title="主题")
        self.assertEqual(self.kb.get(first["id"])["content"], "先前正文")
        self.assertEqual(config.INDEX_FILE.read_bytes(), before)
        self.assertEqual(len(self.kb.all_entries()), 1)
        self.assertEqual(KnowledgeBase().scan()["total"], 1)
        self.assertFalse(list(self.kb.root.rglob("*.tmp")))

    def test_failed_publish_leaves_existing_file_untouched(self):
        def publish_elsewhere(tmp, destination):
            destination.write_text("已有文件", encoding="utf-8")
            raise FileExistsError()
        with patch("app.knowledge.os.link", side_effect=publish_elsewhere):
            with self.assertRaises(FileExistsError):
                self.kb.add("并发请求")
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.kb.root.rglob("*.md")],
                         ["已有文件"])
        self.assertFalse(list(self.kb.root.rglob("*.tmp")))
        self.assertFalse(self.kb.all_entries())

    def test_fsync_failure_does_not_leave_files(self):
        with patch("app.knowledge.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.kb.add("未完成")
        self.assertFalse(list(self.kb.root.rglob("*.md")))
        self.assertFalse(list(self.kb.root.rglob("*.tmp")))
        self.assertFalse(self.kb.all_entries())


if __name__ == "__main__":
    unittest.main()
