"""会话同步：采集聊天列表并写入数据库。

"已投递"（BOSS 里叫"有交换"）的数据来自 BOSS 自己的筛选接口：
  /wapi/zprelation/friend/geekFilterByLabel?labelId=0   → 全部会话（含 friendId/name/brandName）
  /wapi/zprelation/friend/geekFilterByLabel?labelId=1   → 投递过简历的 friendId 列表
接口返回的顺序与页面渲染顺序一致，所以先取全量、再取"有交换"的 friendId，
把对应的会话标为已投递即可。直接读接口比模拟点击页面筛选可靠——实测点击后
列表不会刷新，也不会发出任何请求。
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

# 直接读 BOSS 的筛选接口：labelId=0 是全量会话，labelId=1 是"有交换"（投过简历）。
# 两者的 friendId 能一一对应，取交集即得已投递会话的姓名/公司/职位。
APPLIED_API_JS = """(() => {
  const get = (id) => fetch('/wapi/zprelation/friend/geekFilterByLabel?labelId=' + id, {
    credentials: 'include',
    headers: { 'Accept': 'application/json, text/plain, */*' },
  }).then((r) => r.json());
  return Promise.all([get(0), get(1)]).then(([all, exchange]) => {
    const applied = new Set((exchange?.zpData?.friendList || []).map((x) => x.friendId));
    const rows = (all?.zpData?.friendList || [])
      .filter((x) => applied.has(x.friendId))
      .map((x) => ({
        name: x.name || '',
        company: x.brandName || '',
        title: x.jobName || x.positionName || '',
        timestamp: x.updateTime || 0,
      }));
    return JSON.stringify(rows);
  });
})()"""

READY_JS = "!!document.querySelector(%s)" % json.dumps(selectors.CHAT_ENTRY)

SCROLL_JS = """(() => {
  const el = document.querySelector(__SCROLL__);
  if (!el) return '0/0';
  el.scrollTop = el.scrollHeight;
  return el.scrollTop + '/' + el.scrollHeight;
})()""".replace("__SCROLL__", json.dumps(selectors.CHAT_SCROLL))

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


def _scroll_collect(browser, session_id: str, collect_js: str,
                    screens: int = FULL_SCREENS, pause: float = 1.2) -> dict[str, dict[str, Any]]:
    """滚屏 + COLLECT，返回 key → row。"""
    rows: dict[str, dict[str, Any]] = {}
    prev_scroll = ""
    no_new_streak = 0
    for _ in range(screens):
        try:
            batch = json.loads(browser.evaluate(session_id, collect_js) or "[]")
        except (json.JSONDecodeError, TypeError):
            batch = []
        old_keys = set(rows.keys())
        for raw in batch:
            if not raw.get("name"):
                continue
            key = conversation_key(raw)
            status = raw.get("status", "")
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
                    "dom_status": status,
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


def fetch_applied(browser, session_id: str) -> list[dict[str, Any]]:
    """读取 BOSS「有交换」筛选结果（投递过简历的会话）。失败时返回空列表。"""
    try:
        raw = browser.evaluate(session_id, APPLIED_API_JS)
        data = json.loads(raw or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    return data if isinstance(data, list) else []


def merge_applied(rows: dict[str, dict[str, Any]], applied: list[dict[str, Any]]) -> int:
    """把投递过简历的会话全部标为已投递，返回标记条数。

    投过简历的会话从「已回复」等其他页签挪到「已投递」，不重复展示。
    """
    index = {(row.get("name"), row.get("company")): key for key, row in rows.items()}
    marked = 0
    for item in applied:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        company = str(item.get("company") or "").strip()
        title = str(item.get("title") or "").strip()
        key = index.get((name, company))
        if key:
            rows[key]["status"] = "status-applied"
            rows[key]["status_text"] = "已投递"
            marked += 1
            continue
        # DOM 没滚到的会话：直接用接口数据补一条
        new_key = conversation_key({"name": name, "company": company, "title": title})
        if new_key in rows:
            continue
        stamp = int(item.get("timestamp") or 0) // 1000
        rows[new_key] = {
            "key": new_key,
            "name": name,
            "company": company,
            "title": title,
            "status": "status-applied",
            "status_text": "已投递",
            "last_msg": "",
            "time_text": "",
            "last_time": time.strftime("%Y-%m-%d", time.localtime(stamp)) if stamp else "",
            "extras": json.dumps({"source": "geekFilterByLabel"}, ensure_ascii=False),
        }
        marked += 1
    return marked


def sync(service, full: bool = False, pause: float = 1.2) -> dict[str, Any]:
    """全量：滚屏抓全部会话 + 接口标记已投递。增量：只抓全部首屏。"""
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

        rows = _scroll_collect(browser, session, COLLECT_JS,
                               screens=FULL_SCREENS if full else 1, pause=pause)

        if full:
            merge_applied(rows, fetch_applied(browser, session))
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
