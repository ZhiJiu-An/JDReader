"""SQLite 存储：会话、面试、JD 库。"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any

from . import paths

SCHEMA_VERSION = 5

STAGES = ("已投递", "沟通中", "面试中", "已发 Offer", "已关闭")

# 三个跟进阈值：只允许 1–60 的整数。
THRESHOLD_SETTINGS = ("read_days", "alert_days", "applied_days")

DEFAULT_SETTINGS = {
    "auto_sync": "0",
    "auto_interval": "15",
    "auto_paused_until": "0",
    "last_auto_at": "0",
    "auto_failures": "0",
    "auto_error": "",
    "read_days": "1",
    "alert_days": "3",
    "applied_days": "3",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(
    key TEXT PRIMARY KEY,
    name TEXT, company TEXT, title TEXT,
    status TEXT, status_text TEXT,
    last_msg TEXT, time_text TEXT, last_time TEXT,
    first_seen TEXT, last_seen TEXT,
    extras TEXT, followed_up_at TEXT
);
CREATE TABLE IF NOT EXISTS interviews(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT, title TEXT, hr_name TEXT, round TEXT,
    when_text TEXT, note TEXT, status TEXT DEFAULT '待确认',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS jds(
    job_id TEXT PRIMARY KEY,
    title TEXT, company TEXT, salary TEXT,
    city TEXT, payload TEXT, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS sync_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT, total INTEGER, new_count INTEGER, mode TEXT
);
"""

MIGRATIONS = {
    2: """
CREATE TABLE IF NOT EXISTS applications(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT UNIQUE,
    conversation_key TEXT,
    company TEXT, title TEXT, stage TEXT,
    applied_at TEXT, updated_at TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS idx_jds_company ON jds(company);
CREATE INDEX IF NOT EXISTS idx_jds_title ON jds(title);
""",
    3: """
CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS notifications(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT, conversation_key TEXT, text TEXT,
    created_at TEXT, shown INTEGER DEFAULT 0
);
""",
    4: """
    SELECT 1;  -- 幂等占位：extras 已在 CREATE TABLE 里，旧库升级时 _migrate 会补
    """,
    5: """
    SELECT 1;  -- 幂等占位：followed_up_at / jds.city 由 _migrate 用 _ensure_column 补
    """,
}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """列不存在才加。SQLite ALTER TABLE ADD COLUMN 不能重复执行。"""
    info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {row["name"] for row in info}
    if column not in existing:
        conn.executescript(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return
    for target in range(version + 1, SCHEMA_VERSION + 1):
        script = MIGRATIONS.get(target)
        if script:
            conn.executescript(script)
    # v4 幂等补丁：无论 CREATE TABLE 是否已含 extras，都确保列存在
    if SCHEMA_VERSION >= 4:
        _ensure_column(conn, "conversations", "extras", "extras TEXT")
    # v5：会话「已跟进」标记与 JD 城市列；旧库靠 ALTER 补，全新库已在 CREATE TABLE 里
    if SCHEMA_VERSION >= 5:
        _ensure_column(conn, "conversations", "followed_up_at", "followed_up_at TEXT")
        _ensure_column(conn, "jds", "city", "city TEXT")
        _backfill_jd_city(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jds_city ON jds(city)")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(paths.ensure_db(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def parse_time_text(text: str, ref: time.struct_time | None = None) -> str:
    """把 BOSS 的相对时间（14:48 / 昨天 / 11月17日）转成 YYYY-MM-DD。"""
    text = (text or "").strip()
    today = time.localtime() if ref is None else ref
    if not text:
        return ""
    if len(text) >= 4 and text[2] == ":":
        return time.strftime("%Y-%m-%d", today)
    if text == "昨天":
        return time.strftime("%Y-%m-%d", time.localtime(time.mktime(today) - 86400))
    if text == "前天":
        return time.strftime("%Y-%m-%d", time.localtime(time.mktime(today) - 172800))
    for sep in ("月", "-"):
        if sep in text:
            parts = text.replace("月", "-").replace("日", "").split("-")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                month, day = int(parts[0]), int(parts[1])
                year = today.tm_year
                guess = time.strptime(f"{year}-{month:02d}-{day:02d}", "%Y-%m-%d")
                if time.mktime(guess) > time.mktime(today) + 86400:
                    guess = time.strptime(f"{year - 1}-{month:02d}-{day:02d}", "%Y-%m-%d")
                return time.strftime("%Y-%m-%d", guess)
    return ""


def upsert_conversations(rows: list[dict[str, Any]]) -> int:
    """写入会话，返回新增条数。"""
    conn = connect()
    new_count = 0
    stamp = now()
    try:
        for row in rows:
            key = row["key"]
            exists = conn.execute("SELECT 1 FROM conversations WHERE key = ?", (key,)).fetchone()
            if not exists:
                new_count += 1
            conn.execute(
                """INSERT INTO conversations(key,name,company,title,status,status_text,last_msg,
                                             time_text,last_time,first_seen,last_seen,extras)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                     status=excluded.status, status_text=excluded.status_text,
                     last_msg=excluded.last_msg, time_text=excluded.time_text,
                     last_time=excluded.last_time, last_seen=excluded.last_seen,
                     extras=COALESCE(excluded.extras, conversations.extras)""",
                (
                    key, row["name"], row["company"], row["title"],
                    row["status"], row["status_text"], row["last_msg"],
                    row["time_text"], row["last_time"], stamp, stamp,
                    row.get("extras"),
                ),
            )
        conn.execute(
            "INSERT INTO sync_log(at,total,new_count,mode) VALUES(?,?,?,?)",
            (stamp, len(rows), new_count, "full" if len(rows) > 60 else "quick"),
        )
        conn.commit()
    finally:
        conn.close()
    return new_count


def save_jd(job: dict[str, Any]) -> None:
    conn = connect()
    try:
        conn.execute(
            """INSERT INTO jds(job_id,title,company,salary,city,payload,fetched_at) VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(job_id) DO UPDATE SET
                 title=excluded.title, company=excluded.company, salary=excluded.salary,
                 city=excluded.city, payload=excluded.payload, fetched_at=excluded.fetched_at""",
            (
                job.get("job_id") or job.get("url", ""),
                job.get("title", ""), job.get("company", ""), job.get("salary", ""),
                job.get("city", ""),
                json.dumps(job, ensure_ascii=False), job.get("fetched_at") or now(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _payload_of(raw: Any) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _backfill_jd_city(conn: sqlite3.Connection) -> None:
    """把旧库里只存在于 payload 的城市写回 city 列；单条 JSON 损坏时跳过。"""
    rows = conn.execute(
        "SELECT job_id, payload FROM jds WHERE (city IS NULL OR city = '')"
        " AND payload IS NOT NULL AND payload != ''"
    ).fetchall()
    for row in rows:
        city = _payload_of(row["payload"]).get("city")
        if isinstance(city, str) and city.strip():
            conn.execute("UPDATE jds SET city = ? WHERE job_id = ?", (city.strip(), row["job_id"]))


SALARY_BUCKET_LABELS = {
    "lt10": "10K 以下",
    "10to20": "10-20K",
    "20to30": "20-30K",
    "gte30": "30K 以上",
    "negotiable": "面议",
}


def salary_bucket(salary: str) -> str:
    """按薪资文本里的第一个数字（下限）归类到预设区间。"""
    text = (salary or "").strip()
    if not text:
        return "negotiable"
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return "negotiable"
    value = float(match.group(0))
    if value < 10:
        return "lt10"
    if value < 20:
        return "10to20"
    if value < 30:
        return "20to30"
    return "gte30"


# list_jds 的形参也叫 salary_bucket，这里留个别名避免同名遮蔽。
_bucket_of = salary_bucket


def list_jds(keyword: str = "", limit: int = 200, company: str = "", city: str = "",
             salary_bucket: str = "") -> list[dict[str, Any]]:
    """JD 历史列表，按采集时间倒序；关键词与公司/城市/薪资区间可叠加。"""
    conn = connect()
    try:
        sql = "SELECT job_id,title,company,salary,city,payload,fetched_at FROM jds"
        clauses: list[str] = []
        args: list[Any] = []
        keyword = (keyword or "").strip()
        if keyword:
            like = f"%{keyword}%"
            clauses.append("(title LIKE ? OR company LIKE ? OR payload LIKE ?)")
            args.extend([like, like, like])
        company = (company or "").strip()
        if company:
            clauses.append("company = ?")
            args.append(company)
        city = (city or "").strip()
        if city:
            clauses.append("city = ?")
            args.append(city)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY fetched_at DESC, rowid DESC"
        wanted_bucket = (salary_bucket or "").strip()
        cap = max(1, int(limit))
        items = []
        for row in conn.execute(sql, args):
            job = _payload_of(row["payload"])
            title = row["title"] or job.get("title", "")
            company_name = row["company"] or job.get("company", "")
            pay = row["salary"] or job.get("salary", "")
            if wanted_bucket and _bucket_of(pay) != wanted_bucket:
                continue
            items.append({
                "job_id": row["job_id"],
                "title": title,
                "company": company_name,
                "salary": pay,
                "city": row["city"] or job.get("city", ""),
                "url": job.get("url", ""),
                "fetched_at": row["fetched_at"],
            })
            if len(items) >= cap:
                break
        return items
    finally:
        conn.close()


def jd_facets() -> dict[str, list[str]]:
    """JD 库里实际存在的公司名与城市，按出现频次倒序，供前端下拉使用。"""
    conn = connect()
    try:
        companies = [row[0] for row in conn.execute(
            "SELECT company FROM jds WHERE company IS NOT NULL AND company != ''"
            " GROUP BY company ORDER BY COUNT(*) DESC, company")]
        cities = [row[0] for row in conn.execute(
            "SELECT city FROM jds WHERE city IS NOT NULL AND city != ''"
            " GROUP BY city ORDER BY COUNT(*) DESC, city")]
        return {"companies": companies, "cities": cities}
    finally:
        conn.close()


def count_jds() -> int:
    conn = connect()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM jds").fetchone()[0])
    finally:
        conn.close()


def get_jd(job_id: str) -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT job_id,title,company,salary,payload,fetched_at FROM jds WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    job = _payload_of(row["payload"])
    job["job_id"] = job.get("job_id") or row["job_id"]
    job["title"] = job.get("title") or row["title"] or ""
    job["company"] = job.get("company") or row["company"] or ""
    job["salary"] = job.get("salary") or row["salary"] or ""
    job["fetched_at"] = job.get("fetched_at") or row["fetched_at"] or ""
    return job


def delete_jd(job_id: str) -> bool:
    conn = connect()
    try:
        cursor = conn.execute("DELETE FROM jds WHERE job_id = ?", (job_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def list_conversations(status: str = "", limit: int = 500) -> list[dict[str, Any]]:
    conn = connect()
    try:
        sql = "SELECT * FROM conversations"
        args: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY last_time DESC, last_seen DESC LIMIT ?"
        args.append(limit)
        return [dict(row) for row in conn.execute(sql, args)]
    finally:
        conn.close()


def mark_followups(keys: list[str], followed: bool) -> int:
    """批量标记/取消标记「已跟进」，返回命中的会话条数。"""
    clean = [str(key) for key in keys if str(key).strip()]
    if not clean:
        return 0
    conn = connect()
    try:
        marks = ",".join("?" * len(clean))
        if followed:
            value = time.strftime("%Y-%m-%d")
            cursor = conn.execute(
                f"UPDATE conversations SET followed_up_at = ? WHERE key IN ({marks})",
                [value, *clean],
            )
        else:
            cursor = conn.execute(
                f"UPDATE conversations SET followed_up_at = NULL WHERE key IN ({marks})",
                clean,
            )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def _days_since(date_text: str) -> int:
    try:
        stamp = time.mktime(time.strptime(date_text, "%Y-%m-%d"))
    except (ValueError, TypeError):
        return 0
    today = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    return max(0, int((today - stamp) // 86400))


def dashboard(read_days: int = 1, alert_days: int = 3, applied_days: int = 3) -> dict[str, Any]:
    conn = connect()
    try:
        counts: dict[str, int] = {}
        for row in conn.execute("SELECT status, COUNT(*) AS c FROM conversations GROUP BY status"):
            counts[row["status"] or "replied"] = row["c"]
        total = sum(counts.values())
        today = time.strftime("%Y-%m-%d")
        today_active = conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE last_time = ?", (today,)
        ).fetchone()[0]
        last_sync = conn.execute(
            "SELECT at,total,new_count,mode FROM sync_log ORDER BY id DESC LIMIT 1"
        ).fetchone()

        followups = []
        for row in conn.execute("SELECT * FROM conversations"):
            status = row["status"] or "replied"
            followed_at = row["followed_up_at"] or ""
            last_time = row["last_time"] or ""
            # 已标记且没有更新的消息：跳过；last_time 晚于标记日期说明有 HR 新消息，标记失效
            if followed_at and (not last_time or last_time <= followed_at):
                continue
            days = _days_since(last_time)
            label_map = {
                "status-read": "已读未回",
                "status-delivery": "送达未读",
                "status-applied": "已投递无回复",
                "status-interview": "有面试",
                "": "已回复",
            }
            status_text = label_map.get(status, row["status_text"] or status)
            if status == "status-read" and days >= read_days:
                urgency = "alert" if days >= alert_days else "warn"
            elif status == "status-delivery" and days >= alert_days:
                urgency = "alert"
            elif status == "status-applied" and days >= applied_days:
                # 已投递太久没动静，给一个温和告警（alert_days 触发 alert）
                urgency = "alert" if days >= alert_days else "warn"
            else:
                continue
            followups.append({
                "key": row["key"], "name": row["name"], "company": row["company"],
                "title": row["title"], "status": status,
                "status_text": status_text,
                "last_msg": row["last_msg"], "last_time": row["last_time"],
                "days": days, "urgency": urgency,
            })
        followups.sort(key=lambda item: (-item["days"], item["company"]))
        interviews = [dict(row) for row in conn.execute(
            "SELECT * FROM interviews ORDER BY id DESC LIMIT 100")]
        return {
            "total": total,
            "delivery": counts.get("status-delivery", 0),
            "read": counts.get("status-read", 0),
            "applied": counts.get("status-applied", 0),
            "interview": counts.get("status-interview", 0),
            "replied": counts.get("replied", 0),
            "today_active": today_active,
            "followups": followups,
            "interviews": interviews,
            "last_sync": dict(last_sync) if last_sync else None,
        }
    finally:
        conn.close()


def add_interview(payload: dict[str, Any]) -> dict[str, Any]:
    conn = connect()
    try:
        cursor = conn.execute(
            "INSERT INTO interviews(company,title,hr_name,round,when_text,note,status,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                payload.get("company", ""), payload.get("title", ""),
                payload.get("hr_name", ""), payload.get("round", ""),
                payload.get("when_text", ""), payload.get("note", ""),
                payload.get("status", "待确认"), now(),
            ),
        )
        conn.commit()
        return {"id": cursor.lastrowid}
    finally:
        conn.close()


def update_interview(item_id: int, status: str) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE interviews SET status = ? WHERE id = ?", (status, item_id))
        conn.commit()
    finally:
        conn.close()


def delete_interview(item_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM interviews WHERE id = ?", (item_id,))
        conn.commit()
    finally:
        conn.close()


# ---------- 投递档案 ----------
def list_applications() -> list[dict[str, Any]]:
    conn = connect()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM applications ORDER BY updated_at DESC, id DESC")]
    finally:
        conn.close()


def add_application(payload: dict[str, Any]) -> dict[str, Any]:
    job_id = str(payload.get("job_id") or "").strip()
    conversation_key = str(payload.get("conversation_key") or "").strip()
    conn = connect()
    try:
        existing = None
        if job_id:
            existing = conn.execute(
                "SELECT * FROM applications WHERE job_id = ?", (job_id,)).fetchone()
        elif conversation_key:
            existing = conn.execute(
                "SELECT * FROM applications WHERE conversation_key = ?", (conversation_key,)).fetchone()
        if existing:
            return {"id": existing["id"], "created": False}
        stage = str(payload.get("stage") or STAGES[0])
        if stage not in STAGES:
            stage = STAGES[0]
        stamp = now()
        cursor = conn.execute(
            "INSERT INTO applications(job_id,conversation_key,company,title,stage,applied_at,updated_at,note)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                job_id or None, conversation_key or None,
                payload.get("company", ""), payload.get("title", ""), stage,
                payload.get("applied_at") or stamp, stamp, payload.get("note", ""),
            ),
        )
        conn.commit()
        return {"id": cursor.lastrowid, "created": True}
    finally:
        conn.close()


def update_application(item_id: int, stage: str = "", note: str | None = None) -> None:
    conn = connect()
    try:
        if stage:
            conn.execute("UPDATE applications SET stage = ?, updated_at = ? WHERE id = ?",
                         (stage, now(), item_id))
        if note is not None:
            conn.execute("UPDATE applications SET note = ?, updated_at = ? WHERE id = ?",
                         (note, now(), item_id))
        conn.commit()
    finally:
        conn.close()


def delete_application(item_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM applications WHERE id = ?", (item_id,))
        conn.commit()
    finally:
        conn.close()


# ---------- 设置 ----------
def get_settings() -> dict[str, str]:
    conn = connect()
    try:
        data = dict(DEFAULT_SETTINGS)
        for row in conn.execute("SELECT key, value FROM settings"):
            data[row["key"]] = row["value"]
        return data
    finally:
        conn.close()


def _valid_threshold(value: Any) -> bool:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return False
    return 1 <= number <= 60


def save_settings(patch: dict[str, Any]) -> dict[str, str]:
    # 阈值非法时整批拒绝，避免出现「改了一半」的状态。
    if any(key in patch and not _valid_threshold(patch[key]) for key in THRESHOLD_SETTINGS):
        raise ValueError("跟进阈值需为 1–60 之间的整数")
    conn = connect()
    try:
        for key, value in patch.items():
            if key not in DEFAULT_SETTINGS:
                continue
            if key in THRESHOLD_SETTINGS:
                value = str(int(str(value).strip()))
            conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
        conn.commit()
    finally:
        conn.close()
    return get_settings()


# ---------- 提醒 ----------
def add_notifications(items: list[dict[str, Any]]) -> None:
    if not items:
        return
    conn = connect()
    try:
        stamp = now()
        for item in items:
            conn.execute(
                "INSERT INTO notifications(kind,conversation_key,text,created_at,shown)"
                " VALUES(?,?,?,?,0)",
                (item.get("kind", ""), item.get("conversation_key", ""), item.get("text", ""), stamp),
            )
        conn.commit()
    finally:
        conn.close()


def pending_notifications(limit: int = 20) -> list[dict[str, Any]]:
    conn = connect()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT id,kind,conversation_key,text,created_at FROM notifications"
            " WHERE shown = 0 ORDER BY id DESC LIMIT ?", (limit,))]
    finally:
        conn.close()


def ack_notifications(ids: list[int]) -> None:
    if not ids:
        return
    conn = connect()
    try:
        marks = ",".join("?" * len(ids))
        conn.execute(f"UPDATE notifications SET shown = 1 WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()
