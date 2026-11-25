"""极简 Chrome DevTools Protocol 客户端。

只用标准库实现 WebSocket，直连 Chrome 浏览器级 WebSocket：
- 从 DevToolsActivePort 读取端口与 ws 路径（Chrome 默认配置下只暴露 WebSocket，/json/* 会 404）
- 通过 Target.createTarget / Target.attachToTarget 打开后台标签页
- 用 Runtime.evaluate 在页面里执行 JS

不启动任何常驻子进程，避免"代理进程被回收 / 端口占用"导致的长等待。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class CDPError(RuntimeError):
    """CDP 通信或连接失败。"""


_PORT_FILES = (
    "Library/Application Support/Google/Chrome/DevToolsActivePort",
    "Library/Application Support/Google/Chrome Canary/DevToolsActivePort",
    "Library/Application Support/Chromium/DevToolsActivePort",
    ".config/google-chrome/DevToolsActivePort",
    ".config/chromium/DevToolsActivePort",
)


class WebSocket:
    """够用即可的 WebSocket 客户端（文本帧 + ping/pong + 分片）。"""

    def __init__(self, url: str, timeout: float = 3.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "ws":
            raise CDPError(f"不支持的 WebSocket 地址：{url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise CDPError("Chrome 拒绝 WebSocket 握手（调试开关可能已关闭）")
            head += chunk
        status_line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line:
            raise CDPError(f"WebSocket 握手失败：{status_line.decode('latin1')}")
        # 握手后长连接会长时间空闲，放宽读超时，避免误判断线。
        self._sock.settimeout(20)

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def send_text(self, text: str) -> None:
        data = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(data)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        with self._lock:
            self._sock.sendall(bytes(header) + masked)

    def _recv_exact(self, size: int) -> bytes:
        buffer = b""
        while len(buffer) < size:
            chunk = self._sock.recv(size - len(buffer))
            if not chunk:
                raise CDPError("Chrome 连接已断开")
            buffer += chunk
        return buffer

    def _recv_frame(self) -> tuple[bool, int, bytes]:
        first, second = self._recv_exact(2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else None
        payload = self._recv_exact(length) if length else b""
        if mask:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        return fin, opcode, payload

    def recv_text(self) -> str | None:
        """读取一条完整文本消息；连接关闭返回 None。"""
        chunks: list[bytes] = []
        while True:
            fin, opcode, payload = self._recv_frame()
            if opcode == 0x8:  # close
                return None
            if opcode == 0x9:  # ping
                self._send_pong(payload)
                continue
            if opcode == 0xA:  # pong
                continue
            chunks.append(payload)
            if fin:
                return b"".join(chunks).decode("utf-8", "replace")

    def _send_pong(self, payload: bytes) -> None:
        header = bytearray([0x8A])
        header.append(0x80 | len(payload))
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        with self._lock:
            self._sock.sendall(bytes(header) + masked)


def find_chrome() -> tuple[str, str] | None:
    """返回 (ws 地址, 浏览器名称)；找不到可用的调试端口时返回 None。"""
    home = Path.home()
    for relative in _PORT_FILES:
        path = home / relative
        try:
            lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except OSError:
            continue
        if len(lines) < 2 or not lines[1].startswith("/"):
            continue
        port = int(lines[0]) if lines[0].isdigit() else 0
        if not port:
            continue
        name = "Chromium" if "Chromium" in relative else "Google Chrome"
        return f"ws://127.0.0.1:{port}{lines[1]}", name
    return None


def probe_chrome(timeout: float = 2.5) -> tuple[bool, str]:
    """快速验证 Chrome 调试通道是否真的可用。

    Chrome 136+ 默认配置下：端口会照常监听，但没勾选"允许远程调试"时
    WebSocket 握手不会返回任何数据（表现为超时），所以必须真实握手才算可用。
    """
    found = find_chrome()
    if not found:
        return False, "未找到 Chrome 调试端口，请先打开 Chrome 并允许远程调试"
    ws_url, _ = found
    try:
        started = time.time()
        ws = WebSocket(ws_url, timeout=timeout)
        ws.close()
        return True, f"已连接（{time.time() - started:.2f}s）"
    except (CDPError, OSError) as exc:
        if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
            return False, "Chrome 调试未授权：请在 chrome://inspect/#remote-debugging 勾选 Allow remote debugging"
        return False, f"连接 Chrome 失败：{exc}"


class Browser:
    """浏览器级 CDP 会话。"""

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self._ws = WebSocket(ws_url)
        self._seq = 0
        self._lock = threading.Lock()

    def close(self) -> None:
        self._ws.close()

    def call(self, method: str, params: dict[str, Any] | None = None, session_id: str = "") -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            message_id = self._seq
            payload: dict[str, Any] = {"id": message_id, "method": method, "params": params or {}}
            if session_id:
                payload["sessionId"] = session_id
            self._ws.send_text(json.dumps(payload))
            deadline = time.time() + 20
            while time.time() < deadline:
                raw = self._ws.recv_text()
                if raw is None:
                    raise CDPError("Chrome 连接已断开")
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if message.get("id") != message_id:
                    continue
                if "error" in message:
                    error = message["error"]
                    raise CDPError(f"{method} 失败：{error.get('message') or error}")
                return message.get("result") or {}
            raise CDPError(f"{method} 超时")

    def open_tab(self, url: str) -> tuple[str, str]:
        result = self.call("Target.createTarget", {"url": url, "background": True})
        target_id = str(result.get("targetId") or "")
        if not target_id:
            raise CDPError("无法创建标签页")
        attached = self.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        session_id = str(attached.get("sessionId") or "")
        if not session_id:
            self.close_tab(target_id)
            raise CDPError("无法附加到标签页")
        return target_id, session_id

    def close_tab(self, target_id: str) -> None:
        try:
            self.call("Target.closeTarget", {"targetId": target_id})
        except CDPError:
            pass

    def evaluate(self, session_id: str, expression: str) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            session_id=session_id,
        )
        if result.get("exceptionDetails"):
            raise CDPError(str(result["exceptionDetails"].get("text") or "页面脚本执行失败"))
        return (result.get("result") or {}).get("value")
