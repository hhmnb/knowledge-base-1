import unittest
import sys
from pathlib import Path

# 确保项目根目录在 sys.path 中（使用绝对路径）
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from knowledge_base.core.config import VAULT, has_api
from knowledge_base.core.utils import now_s, now_d, log

class TestCore(unittest.TestCase):
    def test_vault_path_exists_or_creatable(self):
        """VAULT 的父目录应该存在（桌面肯定存在）"""
        self.assertTrue(VAULT.parent.exists(), f"父目录 {VAULT.parent} 不存在")

    def test_now_s_format(self):
        """时间格式应为 YYYY-MM-DD HH:MM"""
        self.assertRegex(now_s(), r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}')

    def test_now_d_format(self):
        self.assertRegex(now_d(), r'\d{4}-\d{2}-\d{2}')

    def test_log_no_error(self):
        """log 函数应不抛异常"""
        try:
            log("测试消息")
        except Exception as e:
            self.fail(f"log() 异常: {e}")

class TestImports(unittest.TestCase):
    """验证所有关键模块可导入"""
    def test_import_collectors(self):
        from knowledge_base.collectors import run_fetch, run_download, run_playlist, auto_process
        self.assertTrue(callable(run_fetch))

    def test_import_analyzers(self):
        from knowledge_base.analyzers import run_status, run_search, run_tags, run_review
        self.assertTrue(callable(run_status))

    def test_import_fixers(self):
        from knowledge_base.fixers import run_backup, run_optimize, run_clean
        self.assertTrue(callable(run_backup))

    def test_import_linkers(self):
        from knowledge_base.linkers import run_link, run_relate
        self.assertTrue(callable(run_link))

    def test_import_queue(self):
        from knowledge_base.queue_manager import run_queue
        self.assertTrue(callable(run_queue))

    def test_import_auth(self):
        from knowledge_base.auth.douyin_login import douyin_login
        self.assertTrue(callable(douyin_login))

if __name__ == "__main__":
    unittest.main()