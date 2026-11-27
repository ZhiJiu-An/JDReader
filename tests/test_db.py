"""时间解析与本地存储的单元测试。"""

from __future__ import annotations

import json
import os
import sqlite3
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


class MigrationTest(unittest.TestCase):
    """v4 旧库升级到 v5 的迁移与城市回填。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        conn = sqlite3.connect(Path(self._tmp.name) / "jdreader.db")
        conn.executescript("""
CREATE TABLE conversations(
    key TEXT PRIMARY KEY, name TEXT, company TEXT, title TEXT,
    status TEXT, status_text TEXT, last_msg TEXT, time_text TEXT,
    last_time TEXT, first_seen TEXT, last_seen TEXT, extras TEXT
);
CREATE TABLE jds(
    job_id TEXT PRIMARY KEY, title TEXT, company TEXT, salary TEXT,
    payload TEXT, fetched_at TEXT
);
""")
        good = json.dumps({"city": "上海", "title": "前端"}, ensure_ascii=False)
        conn.execute("INSERT INTO jds VALUES(?,?,?,?,?,?)",
                     ("j1", "前端", "A 公司", "20-30K", good, "2026-11-01 10:00:00"))
        conn.execute("INSERT INTO jds VALUES(?,?,?,?,?,?)",
                     ("j2", "后端", "B 公司", "面议", "{坏 JSON", "2026-11-02 10:00:00"))
        conn.execute("INSERT INTO jds VALUES(?,?,?,?,?,?)",
                     ("j3", "测试", "C 公司", "10-20K", "{}", "2026-11-03 10:00:00"))
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_upgrades_to_v5_and_backfills_city(self) -> None:
        conn = db.connect()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
            conv_cols = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}
            jd_cols = {row["name"] for row in conn.execute("PRAGMA table_info(jds)")}
            self.assertIn("followed_up_at", conv_cols)
            self.assertIn("city", jd_cols)
            cities = {row["job_id"]: row["city"] for row in conn.execute("SELECT job_id, city FROM jds")}
            self.assertEqual(cities["j1"], "上海")
            self.assertIn(cities["j2"], (None, ""))  # 坏 JSON 跳过，保留空值
            self.assertIn(cities["j3"], (None, ""))
            indexes = {row["name"] for row in conn.execute("PRAGMA index_list(jds)")}
            self.assertIn("idx_jds_city", indexes)
        finally:
            conn.close()
        # 重复打开不报错，版本保持 5
        conn = db.connect()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
        finally:
            conn.close()

    def test_fresh_database_starts_at_v5(self) -> None:
        fresh_home = Path(self._tmp.name) / "fresh"
        fresh_home.mkdir()
        os.environ["JDREADER_HOME"] = str(fresh_home)
        conn = db.connect()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
            jd_cols = {row["name"] for row in conn.execute("PRAGMA table_info(jds)")}
            self.assertIn("city", jd_cols)
        finally:
            conn.close()
            os.environ["JDREADER_HOME"] = self._tmp.name


class JdLibraryTest(unittest.TestCase):
    """薪资区间归类与多维筛选。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("JDREADER_HOME")
        os.environ["JDREADER_HOME"] = self._tmp.name
        (Path(self._tmp.name) / "jdreader.db").touch()
        db.save_jd({"job_id": "j1", "title": "前端工程师", "company": "A 公司",
                    "salary": "20-30K", "city": "上海", "url": "https://x/1"})
        db.save_jd({"job_id": "j2", "title": "后端工程师", "company": "B 公司",
                    "salary": "10-20K", "city": "北京", "url": "https://x/2"})
        db.save_jd({"job_id": "j3", "title": "测试工程师", "company": "A 公司",
                    "salary": "30-50K", "city": "上海", "url": "https://x/3"})
        db.save_jd({"job_id": "j4", "title": "产品经理", "company": "C 公司",
                    "salary": "面议", "city": "上海", "url": "https://x/4"})

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("JDREADER_HOME", None)
        else:
            os.environ["JDREADER_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_salary_bucket(self) -> None:
        self.assertEqual(db.salary_bucket("8-12K"), "lt10")
        self.assertEqual(db.salary_bucket("10-20K"), "10to20")
        self.assertEqual(db.salary_bucket("20-30K·14薪"), "20to30")
        self.assertEqual(db.salary_bucket("30-50K"), "gte30")
        self.assertEqual(db.salary_bucket("面议"), "negotiable")
        self.assertEqual(db.salary_bucket(""), "negotiable")
        self.assertEqual(db.salary_bucket("薪资优厚"), "negotiable")

    def test_keyword_and_filters_stack(self) -> None:
        ids = lambda items: [item["job_id"] for item in items]  # noqa: E731
        self.assertEqual(len(db.list_jds("工程师")), 3)
        self.assertEqual(ids(db.list_jds(company="A 公司")), ["j3", "j1"])
        self.assertEqual(set(ids(db.list_jds(city="上海"))), {"j1", "j3", "j4"})
        self.assertEqual(ids(db.list_jds(salary_bucket="20to30")), ["j1"])
        combined = db.list_jds("工程师", company="A 公司", city="上海", salary_bucket="gte30")
        self.assertEqual(ids(combined), ["j3"])
        self.assertEqual(db.list_jds(company="A 公司", salary_bucket="negotiable"), [])

    def test_facets_exclude_empty_and_sort_by_frequency(self) -> None:
        facets = db.jd_facets()
        self.assertEqual(facets["companies"], ["A 公司", "B 公司", "C 公司"])
        self.assertEqual(facets["cities"], ["上海", "北京"])


if __name__ == "__main__":
    unittest.main()
