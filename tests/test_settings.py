"""跟进阈值设置与看板判定的单元测试。"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import db  # noqa: E402


def days_ago(n: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400))


class SettingsTest(unittest.TestCase):
    """用临时目录隔离数据，验证阈值读写。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        (Path(self._tmp.name) / "jdreader.db").touch()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_threshold_defaults(self) -> None:
        settings = db.get_settings()
        self.assertEqual(settings["read_days"], "1")
        self.assertEqual(settings["alert_days"], "3")
        self.assertEqual(settings["applied_days"], "3")

    def test_save_valid_thresholds(self) -> None:
        saved = db.save_settings({"read_days": "2", "alert_days": 5, "applied_days": "10"})
        self.assertEqual(saved["read_days"], "2")
        self.assertEqual(saved["alert_days"], "5")
        self.assertEqual(saved["applied_days"], "10")

    def test_out_of_range_rejected_as_a_batch(self) -> None:
        db.save_settings({"read_days": "2"})
        with self.assertRaises(ValueError):
            db.save_settings({"read_days": "0", "alert_days": "7"})
        with self.assertRaises(ValueError):
            db.save_settings({"applied_days": "61", "auto_interval": "30"})
        settings = db.get_settings()
        # 非法批次整批拒绝：原有阈值不变，同批次里的其他键也不落库
        self.assertEqual(settings["read_days"], "2")
        self.assertEqual(settings["auto_interval"], "15")

    def test_non_integer_rejected(self) -> None:
        with self.assertRaises(ValueError):
            db.save_settings({"read_days": "abc"})
        with self.assertRaises(ValueError):
            db.save_settings({"alert_days": ""})
        self.assertEqual(db.get_settings()["read_days"], "1")


class ThresholdDashboardTest(unittest.TestCase):
    """dashboard() 按传入阈值判定待跟进与告警。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        (Path(self._tmp.name) / "jdreader.db").touch()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    @staticmethod
    def _row(name: str, status: str, last_time: str) -> dict:
        return {
            "key": f"{name}|公司|工程师",
            "name": name, "company": "公司", "title": "工程师",
            "status": status, "status_text": "", "last_msg": "你好",
            "time_text": "", "last_time": last_time,
        }

    def _companies(self, data: dict) -> list[str]:
        return [item["company"] for item in data["followups"]]

    def test_read_threshold_boundary(self) -> None:
        db.upsert_conversations([self._row("张女士", "status-read", days_ago(1))])
        self.assertEqual(len(db.dashboard(read_days=1)["followups"]), 1)
        self.assertEqual(db.dashboard(read_days=2)["followups"], [])

    def test_read_alert_threshold(self) -> None:
        db.upsert_conversations([self._row("张女士", "status-read", days_ago(3))])
        item = db.dashboard(read_days=1, alert_days=3)["followups"][0]
        self.assertEqual(item["urgency"], "alert")
        item = db.dashboard(read_days=1, alert_days=4)["followups"][0]
        self.assertEqual(item["urgency"], "warn")

    def test_delivery_needs_alert_days(self) -> None:
        db.upsert_conversations([self._row("李女士", "status-delivery", days_ago(3))])
        self.assertEqual(db.dashboard(alert_days=3)["followups"][0]["urgency"], "alert")
        self.assertEqual(db.dashboard(alert_days=4)["followups"], [])

    def test_applied_threshold(self) -> None:
        db.upsert_conversations([self._row("王先生", "status-applied", days_ago(3))])
        self.assertEqual(len(db.dashboard(applied_days=3)["followups"]), 1)
        self.assertEqual(db.dashboard(applied_days=4)["followups"], [])


class FollowupMarkTest(unittest.TestCase):
    """「已跟进」标记的写入、失效与取消。"""

    KEY = "张女士|公司|工程师"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        (Path(self._tmp.name) / "jdreader.db").touch()
        db.upsert_conversations([{
            "key": self.KEY, "name": "张女士", "company": "公司", "title": "工程师",
            "status": "status-read", "status_text": "", "last_msg": "你好",
            "time_text": "", "last_time": days_ago(5),
        }])

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    def _force_followed_at(self, value: str) -> None:
        conn = sqlite3.connect(Path(self._tmp.name) / "jdreader.db")
        conn.execute("UPDATE conversations SET followed_up_at = ? WHERE key = ?", (value, self.KEY))
        conn.commit()
        conn.close()

    def test_mark_removes_from_followups(self) -> None:
        self.assertEqual(len(db.dashboard(read_days=1)["followups"]), 1)
        self.assertEqual(db.mark_followups([self.KEY], True), 1)
        self.assertEqual(db.dashboard(read_days=1)["followups"], [])

    def test_newer_message_restores(self) -> None:
        db.mark_followups([self.KEY], True)
        # 模拟「标记发生在 10 天前，5 天前 HR 又发了消息」——标记应失效
        self._force_followed_at(days_ago(10))
        self.assertEqual(len(db.dashboard(read_days=1)["followups"]), 1)

    def test_unmark_restores_immediately(self) -> None:
        db.mark_followups([self.KEY], True)
        self.assertEqual(db.mark_followups([self.KEY], False), 1)
        self.assertEqual(len(db.dashboard(read_days=1)["followups"]), 1)

    def test_empty_keys_is_noop(self) -> None:
        self.assertEqual(db.mark_followups([], True), 0)


if __name__ == "__main__":
    unittest.main()
