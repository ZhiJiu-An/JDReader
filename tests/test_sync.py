"""会话键与状态归类的单元测试。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import sync as sync_mod  # noqa: E402
from jdreader.sync import conversation_key, status_label  # noqa: E402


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

    def _make_eval(self, first_collect: str | callable, second_collect=None,
                   wait_ok: bool = True, scroll_moves: bool = True):
        """按 JS 表达式内容匹配返回值。

        first_collect / second_collect 可以是 str（固定 JSON）或 callable() -> str（每次新数据）。
        """
        def resolve(v):
            return v() if callable(v) else v

        first_done_box = [False]
        scroll_counter = [0]

        def evaluator(session_id: str, js_expr: str):
            if js_expr == sync_mod.READY_JS:
                return True
            if js_expr == sync_mod.CLICK_EXCHANGE_JS:
                first_done_box[0] = True
                return True
            if js_expr == sync_mod.WAIT_APPLIED_JS:
                return {"hasSkel": False, "count": 30, "ok": wait_ok}
            if js_expr == sync_mod.SCROLL_JS:
                if scroll_moves:
                    scroll_counter[0] += 100
                    return f"{scroll_counter[0]}/500"
                return "0/500"
            if js_expr == sync_mod.COLLECT_JS or js_expr == sync_mod.COLLECT_APPLIED_JS:
                if second_collect is not None and first_done_box[0]:
                    return resolve(second_collect)
                return resolve(first_collect)
            return True  # 其他任何 JS

        return evaluator

    def test_full_scan_no_early_exit_when_all_keys_new(self) -> None:
        """每屏 COLLECT 返回全新 key → 跑满 FULL_SCREENS×2 轮，不被 streak 提前停。"""
        counter = [0]

        def first_collect():
            counter[0] += 1
            return _batch(counter[0] * 1000)

        def second_collect():
            counter[0] += 1
            return _batch(50000 + counter[0] * 1000)

        self.browser.evaluate.side_effect = self._make_eval(first_collect, second_collect)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=sync_mod.FULL_SCREENS * 8 * 2):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["total"], sync_mod.FULL_SCREENS * 8 * 2)

    def test_no_new_streak_breaks_first_round_early(self) -> None:
        """第一轮连续 NO_NEW_THRESHOLD 屏返回相同 key → 提前 break 进第二轮。"""
        fixed = json.dumps([{
            "name": "张女士", "company": "A", "title": "前端",
            "time": "12:00", "msg": "hi",
        }])
        second = _batch(9000)  # 全新 key，第二轮跑满

        self.browser.evaluate.side_effect = self._make_eval(fixed, second)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=8):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["mode"], "full")
        self.assertTrue(result["total"] >= 8)

    def test_quick_mode_reads_only_first_screen(self) -> None:
        """full=False 时 screens=1，只 COLLECT 一次，不 SCROLL、不切有交换。"""
        once = _batch(0)
        self.browser.evaluate.side_effect = self._make_eval(once)

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=8):
            result = sync_mod.sync(self.service, full=False, pause=0.01)

        self.assertEqual(result["mode"], "quick")
        self.assertEqual(result["total"], 8)


if __name__ == "__main__":
    unittest.main()
