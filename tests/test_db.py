"""时间解析与本地存储的单元测试。"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import db  # noqa: E402

REF = time.strptime("2026-11-24", "%Y-%m-%d")


class ParseTimeTest(unittest.TestCase):
    def test_clock_means_today(self) -> None:
        self.assertEqual(db.parse_time_text("14:48", REF), "2026-11-24")

    def test_yesterday_and_before(self) -> None:
        self.assertEqual(db.parse_time_text("昨天", REF), "2026-11-23")
        self.assertEqual(db.parse_time_text("前天", REF), "2026-11-22")

    def test_month_day(self) -> None:
        self.assertEqual(db.parse_time_text("11月17日", REF), "2026-11-17")
        self.assertEqual(db.parse_time_text("11-17", REF), "2026-11-17")

    def test_future_date_rolls_back_one_year(self) -> None:
        self.assertEqual(db.parse_time_text("12月31日", REF), "2025-12-31")

    def test_unknown_returns_empty(self) -> None:
        self.assertEqual(db.parse_time_text("上周", REF), "")
        self.assertEqual(db.parse_time_text("", REF), "")


class StoreTest(unittest.TestCase):
    """用临时目录隔离数据，验证写入与看板规则。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        # 预建空库，避免 paths.ensure_db() 从仓库复制真实数据。
        (Path(self._tmp.name) / "jdreader.db").touch()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    @staticmethod
    def _row(name: str, company: str, status: str, last_time: str) -> dict:
        return {
            "key": f"{name}|{company}|工程师",
            "name": name, "company": company, "title": "工程师",
            "status": status, "status_text": "", "last_msg": "你好",
            "time_text": "", "last_time": last_time,
        }

    def test_upsert_is_idempotent(self) -> None:
        row = self._row("张女士", "A 公司", "status-read", db.now())
        self.assertEqual(db.upsert_conversations([row]), 1)
        self.assertEqual(db.upsert_conversations([row]), 0)
        self.assertEqual(len(db.list_conversations()), 1)

    def test_dashboard_followup_rules(self) -> None:
        def days_ago(n: int) -> str:
            return time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400))

        db.upsert_conversations([
            self._row("张女士", "A 公司", "status-read", days_ago(5)),
            self._row("李女士", "B 公司", "status-delivery", days_ago(10)),
            self._row("王先生", "C 公司", "", days_ago(0)),
        ])
        data = db.dashboard()
        self.assertEqual(data["total"], 3)
        self.assertEqual((data["read"], data["delivery"], data["replied"]), (1, 1, 1))
        self.assertEqual(data["today_active"], 1)

        followups = data["followups"]
        self.assertEqual([item["company"] for item in followups], ["B 公司", "A 公司"])
        self.assertEqual([item["urgency"] for item in followups], ["alert", "alert"])
        self.assertEqual(followups[0]["status_text"], "送达未读")
        self.assertEqual(followups[1]["status_text"], "已读未回")

    def test_settings_defaults_and_patch(self) -> None:
        settings = db.get_settings()
        self.assertEqual(settings["auto_sync"], "0")
        self.assertEqual(settings["auto_interval"], "15")

        saved = db.save_settings({"auto_sync": "1", "unknown": "x"})
        self.assertEqual(saved["auto_sync"], "1")
        self.assertNotIn("unknown", saved)

    def test_notifications(self) -> None:
        db.add_notifications([
            {"kind": "read", "conversation_key": "k", "text": "HR 已读"},
            {"kind": "reply", "conversation_key": "k", "text": "有新回复"},
        ])
        items = db.pending_notifications()
        self.assertEqual(len(items), 2)
        db.ack_notifications([item["id"] for item in items])
        self.assertEqual(db.pending_notifications(), [])


if __name__ == "__main__":
    unittest.main()
