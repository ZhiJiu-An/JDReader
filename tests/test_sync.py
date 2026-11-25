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
        self.assertEqual(status_label(""), "已回复")

    def test_unknown_status_falls_back_to_page_text(self) -> None:
        self.assertEqual(status_label("status-weird", "新状态"), "新状态")
        self.assertEqual(status_label("status-weird"), "")


class SyncLoopTest(unittest.TestCase):
    """用 mock browser 验证滚动策略：置顶+120 投递场景下的退出条件。"""

    def setUp(self) -> None:
        self.service = MagicMock()
        self.browser = MagicMock()
        self.service.get_browser.return_value = self.browser
        self.browser.open_tab.return_value = ("target-id", "session-id")
        # 等待 READY_JS 一次就过
        self.browser.evaluate.return_value = True

    def tearDown(self) -> None:
        self.browser.close_tab.assert_called_with("target-id")

    def test_full_scan_uses_raised_screen_cap(self) -> None:
        """full=True 时滚屏上限是 FULL_SCREENS=60，且置顶+120 投递场景下不会因 no_new_streak 提前停。"""
        # 每一屏都要返回全新的 key，避免被 no_new_streak 提前退出。
        def collect_batch(offset: int) -> str:
            return json.dumps([{
                "name": f"HR{i + offset}", "company": "C", "title": "T",
                "time": "12:00", "msg": "hi",
            } for i in range(8)])

        # side_effect 顺序：READY + (COLLECT, SCROLL) × FULL_SCREENS
        effect: list = [True]
        for i in range(sync_mod.FULL_SCREENS):
            effect.append(collect_batch(i * 8))
            effect.append(f"{i * 100}/500")
        self.browser.evaluate.side_effect = effect

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=480):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        self.assertEqual(result["mode"], "full")
        # 滚满 FULL_SCREENS 屏，每屏 8 条 → 480 条总记录
        self.assertEqual(result["total"], sync_mod.FULL_SCREENS * 8)

    def test_no_new_streak_triggers_early_exit(self) -> None:
        """连续 NO_NEW_THRESHOLD 屏都没新 key → 提前退出，不硬滚到 FULL_SCREENS。"""
        fixed_batch = json.dumps([{
            "name": "张女士", "company": "A", "title": "前端",
            "time": "12:00", "msg": "hi",
        }])
        effect: list = [True]
        for i in range(sync_mod.FULL_SCREENS):
            effect.append(fixed_batch)
            effect.append(f"{i * 100}/500")
        self.browser.evaluate.side_effect = effect

        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=1):
            result = sync_mod.sync(self.service, full=True, pause=0.01)

        # 屏 0 fresh=1（streak=0）→ SCROLL 执行
        # 屏 1 fresh=0（streak=1）→ SCROLL 执行
        # 屏 2 fresh=0（streak=2）→ SCROLL 执行
        # 屏 3 fresh=0（streak=3）→ break，不 SCROLL
        # 总 evaluate = READY 1 + (COLLECT+SCROLL)*3 + COLLECT*1 = 8
        self.assertEqual(self.browser.evaluate.call_count, 8)
        self.assertEqual(result["total"], 1)

    def test_quick_mode_reads_only_first_screen(self) -> None:
        """full=False 时即使有很多新会话也只读首屏。"""
        self.browser.evaluate.side_effect = [True, json.dumps([{"name": "X", "company": "C", "title": "T", "time": "1:00", "msg": ""}])]
        with patch("jdreader.sync.list_conversations", return_value=[]), \
             patch("jdreader.sync.upsert_conversations", return_value=1):
            result = sync_mod.sync(self.service, full=False, pause=0.01)

        self.assertEqual(result["mode"], "quick")
        # quick 模式只 COLLECT 一次，不 SCROLL
        self.assertEqual(self.browser.evaluate.call_count, 2)  # READY + COLLECT
        self.assertEqual(result["total"], 1)


if __name__ == "__main__":
    unittest.main()
