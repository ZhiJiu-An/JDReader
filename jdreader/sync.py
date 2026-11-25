"""会话同步：采集聊天列表并写入数据库。

BOSS 聊天页的"更多 → 有交换"筛选会把列表切成"投递过简历的"这 21 条，
DOM 里每条仍然带 status 徽章（已读/送达/已回复）。所以最省事的做法是：
  1. 正常打开聊天页，按原有 COLLECT_JS 滚屏抓**全部**会话（status 正常读）；
  2. click 筛选到"有交换"，等 skeleton 消失，再滚屏抓一遍，这一次**全部标 status-applied**；
  3. 两次结果合并，后者覆盖前者的同名 key（status 字段）。

不抓 geekFilterByLabel API、不算差集——筛选就是分类。
"""

from __future__ import annotations

import json
import time
from typing import Any

from . import chrome, selectors
from .db import add_notifications, list_conversations, parse_time_text, upsert_conversations

_COLLECT_SEL = json.dumps({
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
      statusText: (st?.innerText || '').trim(),
    };
  }));
})()""".replace("__SEL__", _COLLECT_SEL)

# 切到"有交换"筛选后，DOM 里的 li 全是投递过简历的，
# message-status 仍然读（已读/送达/已回复），但我们把主 status 统一标为 applied。
COLLECT_APPLIED_JS = COLLECT_JS  # 同一份，归类在 Python 侧做

READY_JS = "!!document.querySelector(%s)" % json.dumps(selectors.CHAT_ENTRY)

SCROLL_JS = """(() => {
  const el = document.querySelector(__SCROLL__);
  if (!el) return '0/0';
  el.scrollTop = el.scrollHeight;
  return el.scrollTop + '/' + el.scrollHeight;
})()""".replace("__SCROLL__", json.dumps(selectors.CHAT_SCROLL))

# 点"更多" → 选"有交换"。DOM 结构在 2026-11-25 验证过。
CLICK_EXCHANGE_JS = """(() => {
  const more = [...document.querySelectorAll('.label-name')].find(el => el.innerText.trim() === '更多');
  if (more) more.click();
  const ex = [...document.querySelectorAll('.more-label span')].find(el => el.innerText.trim() === '有交换');
  if (ex) { ex.click(); return true; }
  return false;
})()"""

WAIT_APPLIED_JS = """(() => {
  // skeleton 消失 + 至少一条 li 出现
  const hasSkel = !!document.querySelector('.skeleton');
  const count = document.querySelectorAll('.chat-content ul li').length;
  return { hasSkel, count, ok: !hasSkel && count > 0 };
})()"""

STATUS_LABEL = {
    "status-read": "已读",
    "status-delivery": "送达",
    "status-applied": "已投递",
    "": "已回复",
}

FULL_SCREENS = 60
NO_NEW_THRESHOLD = 3


def conversation_key(row: dict[str, Any]) -> str:
    return f'{row.get("name", "")}|{row.get("company", "")}|{row.get("title", "")}'


def status_label(status: str, status_text: str = "") -> str:
    return STATUS_LABEL.get(status, status_text or "")


def _scroll_collect(browser, session_id: str, collect_js: str, status_override=None,
                    screens: int = FULL_SCREENS, pause: float = 1.2) -> dict[str, dict[str, Any]]:
    """滚屏 + COLLECT，返回 key → row。

    status_override 可以是字符串（强制覆盖）或 callable(dom_status) -> status。
    """
    rows: dict[str, dict[str, Any]] = {}
    prev_scroll = ""
    no_new_streak = 0
    for screen_idx in range(screens):
        try:
            batch = json.loads(browser.evaluate(session_id, collect_js) or "[]")
        except (json.JSONDecodeError, TypeError):
            batch = []
        old_keys = set(rows.keys())
        for raw in batch:
            if not raw.get("name"):
                continue
            key = conversation_key(raw)
            dom_status = raw.get("status", "")
            if callable(status_override):
                status = status_override(dom_status)
            elif status_override is not None:
                status = status_override
            else:
                status = dom_status
            rows[key] = {
                "key": key,
                "name": raw.get("name", ""),
                "company": raw.get("company", ""),
                "title": raw.get("title", ""),
                "status": status,
                "status_text": status_label(status, raw.get("statusText") or ""),
                "last_msg": raw.get("msg", ""),
                "time_text": raw.get("time", ""),
                "last_time": parse_time_text(raw.get("time", "")),
                "extras": json.dumps({
                    "dom_status": dom_status,
                    "dom_status_text": raw.get("statusText", ""),
                }, ensure_ascii=False),
            }
        # 只有 full 模式（screens > 1）才滚屏 + 提前退出判断
        if screens == 1:
            break
        fresh = len(set(rows.keys()) - old_keys)
        no_new_streak = no_new_streak + 1 if fresh == 0 else 0
        if no_new_streak >= NO_NEW_THRESHOLD:
            break
        pos = str(browser.evaluate(session_id, SCROLL_JS) or "")
        if pos == prev_scroll:
            break
        prev_scroll = pos
        time.sleep(pause)
    return rows


def sync(service, full: bool = False, pause: float = 1.2) -> dict[str, Any]:
    """全量：先抓全部会话，再切"有交换"抓一遍合并。增量：只抓全部首屏。"""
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
        time.sleep(1.5)

        # 1) 全量聊天
        rows = _scroll_collect(browser, session, COLLECT_JS, screens=FULL_SCREENS if full else 1, pause=pause)

        if full:
            # 2) 切"有交换"筛选再滚一遍，全部标 status-applied
            browser.evaluate(session, CLICK_EXCHANGE_JS)
            # 等 skeleton 消失
            for _ in range(15):
                time.sleep(1)
                state = browser.evaluate(session, WAIT_APPLIED_JS) or {}
                if state.get("ok"):
                    break
            applied_rows = _scroll_collect(
                browser, session, COLLECT_APPLIED_JS,
                # 投过简历但 HR 已经回复的，保留"已回复"，避免从「已回复」里消失。
                status_override=lambda dom_status: "" if dom_status == "" else "status-applied",
                screens=FULL_SCREENS, pause=pause,
            )
            rows.update(applied_rows)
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
        if old in ("status-delivery", "status-applied") and status == "status-read":
            events.append({"kind": "read", "conversation_key": key, "text": f"{label}：HR 已读"})
        elif old == "status-applied" and status in ("status-delivery", ""):
            events.append({"kind": "read", "conversation_key": key, "text": f"{label}：简历已送达"})
        elif status == "" and old:
            events.append({"kind": "reply", "conversation_key": key, "text": f"{label}：有新回复"})
    add_notifications(events)
    return len(events)
