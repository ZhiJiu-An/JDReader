"""会话同步：滚动采集聊天列表并写入数据库。"""

from __future__ import annotations

import json
import time
from typing import Any

from . import chrome, selectors
from .db import add_notifications, list_conversations, parse_time_text, upsert_conversations

_SELECTORS_JS = json.dumps({
    "list": selectors.CHAT_LIST_ITEM,
    "time": selectors.CHAT_TIME,
    "name": selectors.CHAT_NAME,
    "nameBox": selectors.CHAT_NAME_BOX,
    "status": selectors.CHAT_STATUS,
    "lastMsg": selectors.CHAT_LAST_MSG,
}, ensure_ascii=False)

COLLECT_JS = """(() => {
  const SEL = __SEL__;
  return JSON.stringify([...document.querySelectorAll(SEL.list)].map((li) => {
    const q = (sel) => li.querySelector(sel);
    const st = q(SEL.status);
    const nameBox = q(SEL.nameBox);
    const spans = nameBox ? [...nameBox.querySelectorAll('span')] : [];
    return {
      time: (q(SEL.time)?.innerText || '').trim(),
      name: (q(SEL.name)?.innerText || '').trim(),
      company: (spans[1]?.innerText || '').trim(),
      title: (spans[spans.length - 1]?.innerText || '').trim(),
      msg: (q(SEL.lastMsg)?.innerText || '').trim(),
      status: st ? (st.className || '').replace('message-status', '').trim() : '',
      statusText: (st?.innerText || '').trim()
    };
  }));
})()""".replace("__SEL__", _SELECTORS_JS)

READY_JS = "!!document.querySelector(%s)" % json.dumps(selectors.CHAT_ENTRY)

SCROLL_JS = """(() => {
  const el = document.querySelector(__SCROLL__);
  if (!el) return '0/0';
  el.scrollTop = el.scrollHeight;
  return el.scrollTop + '/' + el.scrollHeight;
})()""".replace("__SCROLL__", json.dumps(selectors.CHAT_SCROLL))

STATUS_LABEL = {"status-read": "已读", "status-delivery": "送达", "": "已回复"}

# 置顶聊天会把时间排序的会话往下推，滚动屏数要覆盖总投递量 + 一定安全余量。
FULL_SCREENS = 60
# 越过置顶区后，如果连续多屏都没抓到新 key，基本就是真到底了。
# 这个阈值避免硬滚到 FULL_SCREENS 的上限。
NO_NEW_THRESHOLD = 3
QUICK_SCREENS = 1


def conversation_key(row: dict[str, Any]) -> str:
    """会话唯一键：HR 姓名 + 公司 + 职位。"""
    return f'{row.get("name", "")}|{row.get("company", "")}|{row.get("title", "")}'


def status_label(status: str, status_text: str = "") -> str:
    """优先用已知状态码，未知时退回页面上的原始文案。"""
    return STATUS_LABEL.get(status, status_text or "")


def sync(service, full: bool = False, pause: float = 1.2) -> dict[str, Any]:
    """全量滚动采集（full=True）或只读首屏（增量）。"""
    browser = service.get_browser()
    target, session = browser.open_tab(chrome.ENTRY_URL)
    rows: dict[str, dict[str, Any]] = {}
    try:
        deadline = time.time() + 12
        while time.time() < deadline:
            if browser.evaluate(session, READY_JS):
                break
            time.sleep(0.3)
        browser.call("Target.activateTarget", {"targetId": target})
        time.sleep(1.2)

        screens = FULL_SCREENS if full else QUICK_SCREENS
        prev_scroll = ""
        no_new_streak = 0
        for _ in range(screens):
            try:
                batch = json.loads(browser.evaluate(session, COLLECT_JS) or "[]")
            except (json.JSONDecodeError, TypeError):
                batch = []
            old_keys = set(rows.keys())
            for row in batch:
                if not row.get("name"):
                    continue
                key = conversation_key(row)
                row["key"] = key
                row["status"] = row.get("status", "")
                row["status_text"] = status_label(row["status"], row.get("statusText") or "")
                row["last_msg"] = row.get("msg", "")
                row["time_text"] = row.get("time", "")
                row["last_time"] = parse_time_text(row.get("time", ""))
                rows[key] = row
            if not full:
                break
            fresh = len(set(rows.keys()) - old_keys)
            no_new_streak = no_new_streak + 1 if fresh == 0 else 0
            if no_new_streak >= NO_NEW_THRESHOLD:
                break
            pos = str(browser.evaluate(session, SCROLL_JS) or "")
            if pos == prev_scroll:
                break
            prev_scroll = pos
            time.sleep(pause)
    finally:
        browser.close_tab(target)

    before = {row["key"]: (row.get("status") or "") for row in list_conversations(limit=2000)}
    new_count = upsert_conversations(list(rows.values()))
    return {
        "total": len(rows),
        "new": new_count,
        "mode": "full" if full else "quick",
        "notifications": _notify_changes(rows, before),
    }


def _notify_changes(rows: dict[str, dict[str, Any]], before: dict[str, str]) -> int:
    """会话从送达变已读、或出现新回复时留下一条提醒。"""
    after = {row["key"]: row for row in list_conversations(limit=2000)}
    events: list[dict[str, Any]] = []
    for key in rows:
        if key not in before:
            continue
        row = after.get(key)
        if not row:
            continue
        old = before[key]
        status = row.get("status") or ""
        if old == status:
            continue
        label = f'{row.get("company", "")} · {row.get("title", "")}'.strip(" ·")
        if old == "status-delivery" and status == "status-read":
            events.append({"kind": "read", "conversation_key": key, "text": f"{label}：HR 已读"})
        elif status == "" and old:
            events.append({"kind": "reply", "conversation_key": key, "text": f"{label}：有新回复"})
    add_notifications(events)
    return len(events)
