"""管理 JDReader 专用的 Chrome 实例。

为什么不用日常 Chrome：Chrome 136+ 对默认配置的远程调试做了限制，
每次建立连接都要用户手动确认，几乎无法自动化。
独立 user-data-dir 的实例不受该限制：登录一次，之后一直可用。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import paths

PROFILE_DIR = paths.chrome_profile()
PORT_CANDIDATES = (9333, 9344, 9355)
ENTRY_URL = "https://www.zhipin.com/web/geek/chat"
CHROME_ENV = "JDREADER_CHROME"

_INSTALL_HINT = {
    "darwin": "https://www.google.com/chrome/",
    "win32": "https://www.google.com/chrome/",
    "linux": "sudo apt install google-chrome-stable，或从 https://www.google.com/chrome/ 下载",
}


def _candidates() -> list[str]:
    """各平台常见安装位置；Linux 下的裸命令名交给 shutil.which 解析。"""
    if sys.platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("LOCALAPPDATA"),
        ]
        return [
            os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
            for root in roots if root
        ]
    return [
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/snap/bin/chromium",
    ]


def find_chrome() -> str:
    """定位浏览器可执行文件：优先 JDREADER_CHROME，其次常见安装位置。"""
    override = os.environ.get(CHROME_ENV)
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return str(path)
        raise RuntimeError(f"{CHROME_ENV} 指向的文件不存在：{override}")
    for item in _candidates():
        if os.sep in item or (os.altsep and os.altsep in item):
            if Path(item).is_file():
                return item
        else:
            found = shutil.which(item)
            if found:
                return found
    hint = _INSTALL_HINT.get(sys.platform) or _INSTALL_HINT["linux"]
    raise RuntimeError(
        f"没找到 Chrome/Chromium，请先安装：{hint}。"
        f"如果已安装但不在默认位置，用环境变量 {CHROME_ENV} 指定可执行文件路径"
    )


def _port_file() -> Path:
    return PROFILE_DIR / "DevToolsActivePort"


def read_ws() -> str | None:
    try:
        lines = [line.strip() for line in _port_file().read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return None
    if len(lines) < 2 or not lines[0].isdigit() or not lines[1].startswith("/"):
        return None
    return f"ws://127.0.0.1:{lines[0]}{lines[1]}"


def _ws_from_http(port: int) -> str | None:
    """独立配置的 Chrome 会开放 /json/version，可直接拿到浏览器级 ws 地址。"""
    for host in ("127.0.0.1", "[::1]"):
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/json/version", timeout=1) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
        ws_url = data.get("webSocketDebuggerUrl")
        if ws_url:
            return ws_url
    return None


def find_running() -> str | None:
    ws_url = read_ws()
    if ws_url and _handshake_ok(ws_url):
        return ws_url
    for port in PORT_CANDIDATES:
        ws_url = _ws_from_http(port)
        if ws_url and _handshake_ok(ws_url):
            return ws_url
    return None


def _handshake_ok(ws_url: str) -> bool:
    from .cdp import CDPError, WebSocket

    try:
        WebSocket(ws_url, timeout=2.0).close()
        return True
    except (CDPError, OSError):
        return False


def _launch(port: int, bin_path: str) -> None:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    args = [
        bin_path,
        f"--user-data-dir={PROFILE_DIR}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        ENTRY_URL,
    ]
    try:
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise RuntimeError(f"启动 Chrome 失败：{exc}") from exc


def ensure() -> str:
    """确保专用 Chrome 在运行且调试端口可用，返回 WebSocket 地址。"""
    ws_url = find_running()
    if ws_url:
        return ws_url
    bin_path = find_chrome()
    for port in PORT_CANDIDATES:
        _launch(port, bin_path)
        deadline = time.time() + 10
        while time.time() < deadline:
            ws_url = _ws_from_http(port) or read_ws()
            if ws_url and _handshake_ok(ws_url):
                return ws_url
            time.sleep(0.3)
    raise RuntimeError("Chrome 启动超时，请手动打开一次 JDReader 专用 Chrome 后重试")


def is_logged_in(browser, session_id: str) -> bool:
    """通过会话页是否被重定向到登录页判断登录状态。"""
    href = str(browser.evaluate(session_id, "location.href") or "")
    return "/web/user/" not in href and "/login" not in href
