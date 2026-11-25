"""会话键、状态归类与「已投递」合并的单元测试。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import sync as sync_mod  # noqa: E402
from jdreader.sync import conversation_key, merge_applied, status_label  # noqa: E402


class ConversationKeyTest(unittest.TestCase):
    def test_key_joins_three_fields(self) -> None:
        row = {"name": "张女士", "company": "A 公司", "title": "前端工程师"}
        self.assertEqual(conversation_key(row), "张女士|A 公司|前端工程师")

    def test_missing_fields_become_empty(self) -> None:
        self.assertEqual(conversation_key({}), "||")
        self.assertEqual(conversation_key({"name": "张女士"}), "张女士||")


class StatusLabelTest(unittest.TestCase):
    def test_known_status(self) -> None:
        self.assertEqual(status_label("status-read"), "已读")
        self.assertEqual(status_label("status-delivery"), "送达")
        self.assertEqual(status_label("status-applied"), "已投递")
        self.assertEqual(status_label(""), "已回复")

    def test_unknown_status_falls_back_to_page_text(self) -> None:
        self.assertEqual(status_label("status-weird", "新状态"), "新状态")
        self.assertEqual(status_label("status-weird"), "")


def _row(name: str, company: str, title: str, status: str = "status-read") -> dict:
    return {
        "key": conversation_key({"name": name, "company": company, "title": title}),
        "name": name, "company": company, "title": title,
        "status": status, "status_text": status_label(status),
        "last_msg": "", "time_text": "", "last_time": "",
        "extras": None,
    }


class MergeAppliedTest(unittest.TestCase):
    """「有交换」接口结果与 DOM 会话的合并规则。"""

    def test_marks_matching_conversation(self) -> None:
        rows = {"张女士|A 公司|前端": _row("张女士", "A 公司", "前端")}
        marked = merge_applied(rows, [{"name": "张女士", "company": "A 公司", "title": "前端"}])
        self.assertEqual(marked, 1)
        self.assertEqual(rows["张女士|A 公司|前端"]["status"], "status-applied")
        self.assertEqual(rows["张女士|A 公司|前端"]["status_text"], "已投递")

    def test_overrides_replied_conversation(self) -> None:
        """HR 已回复（status 为空）的会话也归到已投递，不重复出现在「已回复」。"""
        rows = {"张女士|A 公司|前端": _row("张女士", "A 公司", "前端", status="")}
        marked = merge_applied(rows, [{"name": "张女士", "company": "A 公司", "title": "前端"}])
        self.assertEqual(marked, 1)
        self.assertEqual(rows["张女士|A 公司|前端"]["status"], "status-applied")
        self.assertEqual(rows["张女士|A 公司|前端"]["status_text"], "已投递")

    def test_adds_missing_conversation(self) -> None:
        """DOM 没滚到的会话，用接口数据补一条已投递记录。"""
        rows: dict = {}
        marked = merge_applied(rows, [{
            "name": "袁女士", "company": "中软国际", "title": "Java",
            "timestamp": 1795502328000,
        }])
        self.assertEqual(marked, 1)
        row = rows["袁女士|中软国际|Java"]
        self.assertEqual(row["status"], "status-applied")
        self.assertEqual(row["status_text"], "已投递")
        self.assertTrue(row["last_time"].startswith("2026-"))

    def test_skips_empty_name(self) -> None:
        rows: dict = {}
        self.assertEqual(merge_applied(rows, [{"name": "", "company": "X"}]), 0)
        self.assertEqual(rows, {})

    def test_matches_by_name_and_company_only(self) -> None:
        """职位名不一致时也能匹配上（DOM 与接口的职位字段来源不同）。"""
        rows = {"张女士|A 公司|前端开发": _row("张女士", "A 公司", "前端开发")}
        marked = merge_applied(rows, [{"name": "张女士", "company": "A 公司", "title": "前端工程师"}])
        self.assertEqual(marked, 1)
        self.assertEqual(rows["张女士|A 公司|前端开发"]["status"], "status-applied")


def _batch(name_offset: int = 0, count: int = 8) -> str:
    return json.dumps([{
        "name": f"HR{i + name_offset}", "company": "C", "title": "T",
        "time": "12:00", "msg": "hi",
    } for i in range(count)])


class SyncLoopTest(unittest.TestCase):
    """用 mock browser 验证 sync 的整体调用序列与退出条件。"""

    def setUp(self) -> None:
        self.service = MagicMock()
        self.browser = MagicMock()
        self.service.get_browser.return_value = self.browser
        self.browser.open_tab.return_value = ("target-id", "session-id")
        self.browser.call.return_value = None

    def tearDown(self) -> None:
        self.browser.close_tab.assert_called_with("target-id")

    def _make_eval(self, collect, applied: str = "[]", scroll_moves: bool = True):
        """按 JS 表达式内容匹配返回值。collect 可以是 str 或 callable() -> str。"""
        scroll_counter = [0]

        def evaluator(session_id: str, js_expr: str):
            if js_expr == sync_mod.READY_JS:
                return True
            if js_expr == sync_mod.APPLIED_API_JS:
                return applied
            if js_expr == sync_mod.SCROLL_JS:
                if scroll_moves:
                    scroll_counter[0] += 100
                    return f"{scroll_counter[0]}/500"
                return "0/500"
            if js_expr == sync_mod.COLLECT_JS:
                return collect() if callable(collect) else collect
            return True

        return evaluator

    def test_full_scan_scrolls_until_no_new_keys(self) -> None:
        """每屏返回全新 key → 跑满 FULL_SCREENS 屏。"""
        counter = [0]

        def collect():
            counter[0] += 1
            return _batch(counter[0] * 1000)

        self.browser.evaluate.side_effect = self._make_eval(collect)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=sync_mod.FULL_SCREENS * 8):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["total"], sync_mod.FULL_SCREENS * 8)

    def test_no_new_streak_breaks_early(self) -> None:
        """连续 NO_NEW_THRESHOLD 屏没有新 key → 提前退出，不滚满 60 屏。"""
        fixed = json.dumps([{"name": "张女士", "company": "A", "title": "前端",
                             "time": "12:00", "msg": "hi"}])
        self.browser.evaluate.side_effect = self._make_eval(fixed)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=1):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["total"], 1)
        # READY + COLLECT(1) + SCROLL(1) + COLLECT(2) + SCROLL(2) + COLLECT(3)
        # + SCROLL(3) + COLLECT(4) + APPLIED_API = 9 次，远小于 60 屏
        self.assertLess(self.browser.evaluate.call_count, 12)

    def test_quick_mode_reads_only_first_screen_and_skips_applied(self) -> None:
        """增量模式只 COLLECT 一次，不滚屏、不查「有交换」接口。"""
        self.browser.evaluate.side_effect = self._make_eval(_batch(0))

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=8):
            result = sync_mod.sync(self.service, full=False, pause=0.01)

        self.assertEqual(result["mode"], "quick")
        self.assertEqual(result["total"], 8)
        self.assertEqual(self.browser.evaluate.call_count, 2)  # READY + COLLECT

    def test_full_marks_applied_from_api(self) -> None:
        """全量模式会读「有交换」接口，把命中的会话标为已投递。"""
        collect = json.dumps([{
            "name": "袁女士", "company": "中软国际", "title": "Java",
            "time": "11-20", "msg": "您好", "status": "status-read",
        }])
        applied = json.dumps([{"name": "袁女士", "company": "中软国际", "title": "Java工程师"}])
        self.browser.evaluate.side_effect = self._make_eval(collect, applied)

        captured: dict = {}

        def fake_upsert(rows):
            captured["rows"] = rows
            return len(rows)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", side_effect=fake_upsert):
            sync_mod.sync(self.service, full=True, pause=0.01)

        row = captured["rows"][0]
        self.assertEqual(row["status"], "status-applied")
        self.assertEqual(row["status_text"], "已投递")

    def test_applied_api_failure_does_not_break_sync(self) -> None:
        """接口返回非法内容时，同步仍能完成，只是没有已投递标记。"""
        self.browser.evaluate.side_effect = self._make_eval(_batch(0), applied="not-json")

        captured: dict = {}

        def fake_upsert(rows):
            captured["rows"] = rows
            return len(rows)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", side_effect=fake_upsert):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["mode"], "full")
        self.assertFalse(any(r["status"] == "status-applied" for r in captured["rows"]))


if __name__ == "__main__":
    unittest.main()
