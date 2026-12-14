"""CDP 客户端：HTTP 发现 + WebSocket 会话 + 事件订阅。

用到的 CDP 域：
  Page / Network / Runtime  —— 拿请求、响应、WS 帧
  Target                    —— 枚举标签页
"""
from __future__ import annotations

import json
import threading
import urllib.request
from typing import Any, Callable

from .ws import WSClient


class CDPError(RuntimeError):
    pass


def http_json(url: str, timeout: float = 5.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def list_targets(host: str = "127.0.0.1", port: int = 9222,
                 timeout: float = 5.0) -> list[dict]:
    """列出所有可调试的目标（标签页/iframe/worker）。"""
    return http_json(f"http://{host}:{port}/json/list", timeout=timeout)


def browser_version(host: str = "127.0.0.1", port: int = 9222,
                    timeout: float = 5.0) -> dict:
    return http_json(f"http://{host}:{port}/json/version", timeout=timeout)


class CDPSession:
    """一条到某个 target 的 CDP 连接。"""

    def __init__(self, ws_url: str):
        self._id = 0
        self._lock = threading.Lock()
        self._pending: dict[int, threading.Event] = {}
        self._results: dict[int, dict] = {}
        self._event_handlers: list[Callable[[str, dict], None]] = []
        self._ws = WSClient(ws_url, self._on_message)

    # ---------------- 收发
    def _on_message(self, raw: str) -> None:
        try:
            d = json.loads(raw)
        except Exception:
            return
        if "id" in d:
            ev = self._pending.pop(d["id"], None)
            self._results[d["id"]] = d
            if ev:
                ev.set()
            return
        method = d.get("method", "")
        for h in list(self._event_handlers):
            try:
                h(method, d.get("params", {}))
            except Exception:
                pass

    def on_event(self, handler: Callable[[str, dict], None]) -> None:
        self._event_handlers.append(handler)

    def call(self, method: str, params: dict | None = None, timeout: float = 10.0) -> dict:
        with self._lock:
            self._id += 1
            mid = self._id
            ev = threading.Event()
            self._pending[mid] = ev
        self._ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not ev.wait(timeout):
            self._pending.pop(mid, None)
            raise CDPError(f"timeout: {method}")
        d = self._results.pop(mid, {})
        if "error" in d:
            raise CDPError(f"{method}: {d['error']}")
        return d.get("result", {})

    def close(self) -> None:
        self._ws.close()


class NetworkRecorder:
    """把 CDP 收到的网络事件整理成可分析的结构。

    核心用途：从 WS 帧里找出"哪条消息、谁发的、什么时间"。
    """

    def __init__(self):
        # 每个 requestId -> {url, method, frames: [...]}
        self.websockets: dict[str, dict] = {}
        self.responses: list[dict] = []
        self.requests: dict[str, dict] = {}
        self._lock = threading.Lock()

    def handle(self, method: str, p: dict) -> None:
        with self._lock:
            if method == "Network.webSocketCreated":
                self.websockets[p.get("requestId", "")] = {
                    "url": p.get("url", ""), "frames": [], "created": p.get("initiator", {})}
            elif method == "Network.webSocketWillSendHandshakeRequest":
                ws = self.websockets.setdefault(p.get("requestId", ""), {"url": "", "frames": []})
                ws["handshake"] = p.get("request", {})
            elif method == "Network.webSocketFrameReceived":
                rid = p.get("requestId", "")
                ws = self.websockets.setdefault(rid, {"url": "", "frames": []})
                ws["frames"].append({"dir": "in", "ts": p.get("timestamp"),
                                     "payload": p.get("response", {}).get("payloadData", "")})
            elif method == "Network.webSocketFrameSent":
                rid = p.get("requestId", "")
                ws = self.websockets.setdefault(rid, {"url": "", "frames": []})
                ws["frames"].append({"dir": "out", "ts": p.get("timestamp"),
                                     "payload": p.get("request", {}).get("payloadData", "")})
            elif method == "Network.requestWillBeSent":
                self.requests[p.get("requestId", "")] = {
                    "url": p.get("request", {}).get("url", ""),
                    "method": p.get("request", {}).get("method", ""),
                    "type": p.get("type", ""),
                }
            elif method == "Network.responseReceived":
                info = self.requests.get(p.get("requestId", ""), {})
                self.responses.append({
                    "requestId": p.get("requestId", ""),
                    "url": info.get("url", p.get("response", {}).get("url", "")),
                    "type": info.get("type", ""),
                    "status": p.get("response", {}).get("status"),
                    "mimeType": p.get("response", {}).get("mimeType", ""),
                })

    def ws_frame_count(self) -> int:
        with self._lock:
            return sum(len(w.get("frames", [])) for w in self.websockets.values())

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "websockets": {k: {"url": v.get("url", ""), "frames": list(v.get("frames", []))}
                               for k, v in self.websockets.items()},
                "responses": list(self.responses),
                "requests": dict(self.requests),
            }
