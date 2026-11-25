"""采集编排：连接 Chrome、打开后台标签页、提取 JD。"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from . import chrome
from .cdp import Browser, CDPError
from .extract import EXTRACT_JS, PROBE_JS, build_job, parse_probe, to_markdown


class FetchError(RuntimeError):
    """采集失败。"""


class JdService:
    """采集服务。

    只维护一条浏览器级 WebSocket 长连接并全程复用：
    Chrome 136+ 对默认配置的每次新连接都会弹一次"允许远程调试"，
    所以绝不能每采集一次就新建连接。
    """

    def __init__(self) -> None:
        self._browser: Browser | None = None
        self._browser_name = ""
        self._lock = threading.Lock()
        self._connect_lock = threading.Lock()
        self._logged_in: bool | None = None

    # ---------- 连接管理 ----------
    def chrome_ready(self) -> str:
        return "JDReader Chrome" if chrome.read_ws() else ""

    def _alive(self) -> bool:
        if not self._browser:
            return False
        try:
            self._browser.call("Browser.getVersion")
            return True
        except (CDPError, OSError):
            try:
                self._browser.close()
            except OSError:
                pass
            self._browser = None
            return False

    def _ensure_browser(self, force: bool = False) -> Browser:
        with self._connect_lock:
            if not force and self._alive():
                return self._browser  # type: ignore[return-value]
            if self._browser:
                self._browser.close()
                self._browser = None
            try:
                ws_url = chrome.ensure()
            except RuntimeError as exc:
                raise FetchError(str(exc)) from exc
            name = "JDReader Chrome"
            try:
                # 只建立这一条连接，全程复用。
                self._browser = Browser(ws_url)
            except (CDPError, OSError) as exc:
                raise FetchError(f"连接 Chrome 失败：{exc}") from exc
            self._browser_name = name
            return self._browser

    def get_browser(self) -> Browser:
        """供同步等模块复用的同一条连接。"""
        return self._ensure_browser()

    def status(self) -> dict[str, Any]:
        """复用已有连接；没有连接时才建立一条，并一直持有。"""
        try:
            browser = self._ensure_browser()
        except FetchError as exc:
            return {"chrome": False, "loggedIn": False, "browser": self.chrome_ready(), "message": str(exc)}
        except Exception as exc:  # 兜底：任何异常都要让前端看到原因
            return {"chrome": False, "loggedIn": False, "browser": "", "message": f"初始化失败：{exc}"}
        if self._logged_in is None:
            self._logged_in = self._check_login(browser)
        message = "已连接" if self._logged_in else "请在打开的 Chrome 窗口里登录 BOSS 直聘"
        return {"chrome": True, "loggedIn": bool(self._logged_in), "browser": self._browser_name, "message": message}

    def reset_login(self) -> None:
        self._logged_in = None

    def _check_login(self, browser: Browser) -> bool:
        target, session = browser.open_tab(chrome.ENTRY_URL)
        try:
            deadline = time.time() + 10
            while time.time() < deadline:
                href = str(browser.evaluate(session, "location.href") or "")
                if "/web/user/" in href or "/login" in href:
                    return False
                if "zhipin.com/web/geek" in href and browser.evaluate(session, "document.readyState") == "complete":
                    return True
                time.sleep(0.3)
            return False
        finally:
            browser.close_tab(target)

    # ---------- 采集 ----------
    def fetch(self, url: str, timeout: float = 8.0) -> dict[str, Any]:
        url = url.strip()
        if not url.lower().startswith(("http://", "https://")):
            raise FetchError("请提供以 http 开头的岗位链接")
        with self._lock:
            return self._fetch_locked(url, timeout)

    def _fetch_locked(self, url: str, timeout: float) -> dict[str, Any]:
        browser = self._ensure_browser()
        try:
            target_id, session_id = browser.open_tab(url)
        except (CDPError, OSError):
            browser = self._ensure_browser(force=True)
            target_id, session_id = browser.open_tab(url)

        try:
            data = self._wait_and_extract(browser, session_id, timeout)
            if not data.get("jd"):
                data = self._wait_and_extract(browser, session_id, 3.0) or data
        finally:
            browser.close_tab(target_id)

        final_url = str(data.get("url") or url)
        diagnostics = str(data.get("diagnostics") or "")
        job = build_job(data, url)
        if job["jd"]:
            try:
                from .db import save_jd

                save_jd(job)
            except Exception:
                pass
            return job
        if "/web/user/" in final_url or "登录" in diagnostics[:600]:
            raise FetchError("页面跳到了登录页，请先在 Chrome 里登录 BOSS 直聘")
        if any(word in diagnostics for word in ("安全验证", "请完成验证", "访问异常")):
            raise FetchError("触发了平台安全验证，请在 Chrome 里手动通过后重试")
        raise FetchError("没解析到职位描述，可能是岗位已下线或页面结构变化")

    def _wait_and_extract(self, browser: Browser, session_id: str, timeout: float) -> dict[str, Any]:
        started = time.time()
        deadline = started + timeout
        while time.time() < deadline:
            probe = parse_probe(browser.evaluate(session_id, PROBE_JS))
            if probe.get("hasJd"):
                time.sleep(0.15)
                break
            href = str(probe.get("href") or "")
            if "/web/user/" in href or "/login" in href:
                break
            if probe.get("state") == "complete" and time.time() - started > 2.0:
                break
            time.sleep(0.15)
        raw = browser.evaluate(session_id, EXTRACT_JS)
        try:
            return json.loads(raw) if isinstance(raw, str) and raw else {}
        except json.JSONDecodeError:
            return {}

    def to_markdown(self, job: dict[str, Any]) -> str:
        return to_markdown(job)
