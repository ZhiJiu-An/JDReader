"""本地 HTTP 服务：静态前端 + 采集接口。只监听 127.0.0.1。"""

from __future__ import annotations

import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .service import FetchError, JdService

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

_service = JdService()
_sync_lock = threading.Lock()


def _dashboard() -> dict[str, Any]:
    """读出看板数据，跟进阈值取自本地设置。"""
    from .db import dashboard as build_dashboard, get_settings

    settings = get_settings()

    def number(key: str, default: int) -> int:
        try:
            return int(settings.get(key, default))
        except (TypeError, ValueError):
            return default

    return build_dashboard(
        read_days=number("read_days", 1),
        alert_days=number("alert_days", 3),
        applied_days=number("applied_days", 3),
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "JDReader/1.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        port = self.server.server_address[1]
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/api/status":
            try:
                if "refresh=1" in self.path:
                    _service.reset_login()
                self._json(200, {"ok": True, **_service.status()})
            except Exception as exc:
                self._json(200, {"ok": False, "chrome": False, "loggedIn": False, "message": f"状态检测失败：{exc}"})
            return
        if path in {"/", "/index.html"}:
            path = "/index.html"
        if path == "/dashboard":
            self.send_response(302)
            self.send_header("Location", "/#track")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/dashboard":
            try:
                self._json(200, {"ok": True, **_dashboard()})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取看板失败：{exc}"})
            return
        if path == "/api/conversations":
            try:
                from .db import list_conversations

                query = parse_qs(urlsplit(self.path).query)
                status = (query.get("status") or [""])[0]
                try:
                    limit = max(1, min(2000, int((query.get("limit") or ["1000"])[0])))
                except ValueError:
                    limit = 1000
                self._json(200, {"ok": True, "items": list_conversations(status, limit)})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取会话失败：{exc}"})
            return
        if path == "/api/applications":
            try:
                from .db import list_applications

                self._json(200, {"ok": True, "items": list_applications()})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取投递档案失败：{exc}"})
            return
        if path == "/api/settings":
            try:
                from .db import get_settings

                self._json(200, {"ok": True, "settings": get_settings()})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取设置失败：{exc}"})
            return
        if path == "/api/notifications":
            try:
                from .db import pending_notifications

                self._json(200, {"ok": True, "items": pending_notifications()})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取提醒失败：{exc}"})
            return
        if path == "/api/jds":
            try:
                from .db import count_jds, list_jds

                query = parse_qs(urlsplit(self.path).query)
                keyword = (query.get("q") or [""])[0]
                company = (query.get("company") or [""])[0]
                city = (query.get("city") or [""])[0]
                salary = (query.get("salary") or [""])[0]
                try:
                    limit = max(1, min(1000, int((query.get("limit") or ["200"])[0])))
                except ValueError:
                    limit = 200
                self._json(200, {
                    "ok": True,
                    "items": list_jds(keyword, limit, company, city, salary),
                    "total": count_jds(),
                })
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取 JD 库失败：{exc}"})
            return
        if path == "/api/jds/facets":
            try:
                from .db import jd_facets

                self._json(200, {"ok": True, **jd_facets()})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取筛选项失败：{exc}"})
            return
        if path.startswith("/api/jds/"):
            job_id = unquote(path[len("/api/jds/"):])
            try:
                from .db import get_jd
                from .extract import to_markdown

                job = get_jd(job_id)
                if job is None:
                    self._json(404, {"ok": False, "error": "没有找到这条 JD"})
                else:
                    self._json(200, {"ok": True, "job": job, "markdown": to_markdown(job)})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"读取 JD 失败：{exc}"})
            return
        if path == "/api/export.xlsx":
            try:
                from .xlsx import build_xlsx

                data = _dashboard()
                rows: list[list[str]] = [["类型", "状态", "姓名/公司", "职位/轮次", "消息/备注", "日期", "跟进天数"]]
                for item in data["followups"]:
                    rows.append(["待跟进", item["status_text"], f'{item["name"]}/{item["company"]}',
                                 item["title"], item["last_msg"], item["last_time"], str(item["days"])])
                for item in data["interviews"]:
                    rows.append(["面试", item.get("status", ""), item.get("company", ""),
                                 item.get("round", ""), item.get("note", ""), item.get("when_text", ""), ""])
                payload = build_xlsx(rows, "投递追踪")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", 'attachment; filename="jdreader-tracking.xlsx"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"导出失败：{exc}"})
            return
        target = (WEB_DIR / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._json(404, {"ok": False, "error": "not found"})
            return
        self._send(200, target.read_bytes(), MIME.get(target.suffix, "application/octet-stream"))

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        routes = {"/api/fetch", "/api/sync", "/api/interviews", "/api/interviews/update",
                  "/api/interviews/delete", "/api/jds/delete", "/api/applications",
                  "/api/applications/update", "/api/applications/delete", "/api/settings",
                  "/api/notifications/ack", "/api/followups"}
        if path not in routes:
            self._json(404, {"ok": False, "error": "not found"})
            return
        if not self._origin_ok():
            self._json(403, {"ok": False, "error": "forbidden origin"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self._json(400, {"ok": False, "error": "请求格式不正确"})
            return

        if path == "/api/fetch":
            try:
                job = _service.fetch(str(payload.get("url") or ""))
                self._json(200, {"ok": True, "job": job, "markdown": _service.to_markdown(job)})
            except FetchError as exc:
                self._json(200, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"采集失败：{exc}"})
            return

        if path == "/api/sync":
            try:
                from .sync import sync as run_sync

                with _sync_lock:
                    result = run_sync(_service, full=bool(payload.get("full")))
                self._json(200, {"ok": True, **result})
            except FetchError as exc:
                self._json(200, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._json(500, {"ok": False, "error": f"同步失败：{exc}"})
            return

        if path == "/api/applications":
            from .db import add_application

            self._json(200, {"ok": True, **add_application(payload)})
            return

        if path.startswith("/api/applications/"):
            from .db import delete_application, update_application

            item_id = int(payload.get("id") or 0)
            if path.endswith("/update"):
                update_application(item_id, str(payload.get("stage") or ""), payload.get("note"))
            else:
                delete_application(item_id)
            self._json(200, {"ok": True})
            return

        if path == "/api/settings":
            from .db import save_settings

            allowed = {key: payload[key] for key in
                       ("auto_sync", "auto_interval", "auto_paused_until",
                        "read_days", "alert_days", "applied_days") if key in payload}
            try:
                settings = save_settings(allowed)
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            self._json(200, {"ok": True, "settings": settings})
            return

        if path == "/api/followups":
            from .db import mark_followups

            keys = payload.get("keys")
            if not isinstance(keys, list) or not any(str(key).strip() for key in keys):
                self._json(400, {"ok": False, "error": "请先选择会话"})
                return
            followed = bool(payload.get("followed", True))
            self._json(200, {"ok": True, "updated": mark_followups(keys, followed)})
            return

        if path == "/api/notifications/ack":
            from .db import ack_notifications

            ids = []
            for value in payload.get("ids") or []:
                try:
                    ids.append(int(value))
                except (TypeError, ValueError):
                    continue
            ack_notifications(ids)
            self._json(200, {"ok": True})
            return

        if path == "/api/jds/delete":
            from .db import delete_jd

            job_id = str(payload.get("job_id") or "").strip()
            if not job_id:
                self._json(400, {"ok": False, "error": "缺少 job_id"})
                return
            self._json(200, {"ok": True, "deleted": delete_jd(job_id)})
            return

        if path == "/api/interviews":
            from .db import add_interview

            self._json(200, {"ok": True, **add_interview(payload)})
            return

        from .db import delete_interview, update_interview

        item_id = int(payload.get("id") or 0)
        if path.endswith("/update"):
            update_interview(item_id, str(payload.get("status") or "待确认"))
        else:
            delete_interview(item_id)
        self._json(200, {"ok": True})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def _auto_sync_loop() -> None:
    """后台自动增量同步；连续失败 3 次后自动关闭并记录原因。"""
    from . import db as store
    from .sync import sync as run_sync

    while True:
        time.sleep(20)
        settings: dict[str, Any] = {}
        try:
            settings = store.get_settings()
            if settings.get("auto_sync") != "1":
                continue
            current = time.time()
            if float(settings.get("auto_paused_until") or 0) > current:
                continue
            try:
                interval = max(5, min(120, int(settings.get("auto_interval") or 15)))
            except ValueError:
                interval = 15
            if current - float(settings.get("last_auto_at") or 0) < interval * 60:
                continue
            with _sync_lock:
                run_sync(_service, full=False)
            store.save_settings({
                "last_auto_at": str(current),
                "auto_failures": "0",
                "auto_error": "",
            })
        except Exception as exc:
            failures = int(settings.get("auto_failures") or 0) + 1
            patch = {"auto_failures": str(failures), "auto_error": str(exc)}
            if failures >= 3:
                patch["auto_sync"] = "0"
            try:
                store.save_settings(patch)
            except Exception:
                pass


def serve(port: int = 8790, open_browser: bool = True) -> int:
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
    except OSError as exc:
        print(f"端口 {port} 不可用：{exc}\n换个端口：python3 run.py --port 8791")
        return 1
    url = f"http://127.0.0.1:{port}"
    print(f"JDReader 已启动：{url}")
    print("按 Ctrl+C 停止。")
    threading.Thread(target=_auto_sync_loop, name="auto-sync", daemon=True).start()
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
    return 0
