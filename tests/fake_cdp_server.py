"""假 CDP 服务端：模拟 Chrome 的 /json/list 与 WebSocket JSON-RPC。

用来验证 CDPSession.call() 的同步等待、id 匹配、错误传播、超时——
这些逻辑之前因为沙箱起不了浏览器而完全没被测过。
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time
import urllib.request

from csagent.cdp.ws import accept_key, encode_frame, read_frame, OP_TEXT


class FakeCDPServer:
    """最小可用的 CDP 端点。

    - GET  /json/version  -> 版本信息
    - GET  /json/list     -> 目标列表
    - WS   /devtools/page/xxx -> JSON-RPC
    """

    def __init__(self):
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.received: list[dict] = []
        self._stop = False
        self._threads: list[threading.Thread] = []
        threading.Thread(target=self._accept_loop, daemon=True).start()

    # ---------------- HTTP
    def url(self, path: str = "") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _accept_loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            t = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            t.start()
            self._threads.append(t)

    def _handle(self, conn: socket.socket) -> None:
        try:
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                c = conn.recv(4096)
                if not c:
                    return
                buf += c
            head, _, rest = bytes(buf).partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if headers.get("upgrade", "").lower() == "websocket":
                self._serve_ws(conn, headers, bytearray(rest))
                return

            body = self._http_body(method, path)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _http_body(self, method: str, path: str) -> bytes:
        if path.startswith("/json/version"):
            d = {"Browser": "FakeCDP/1.0", "webSocketDebuggerUrl":
                 f"ws://127.0.0.1:{self.port}/devtools/browser/fake"}
        elif path.startswith("/json/list"):
            d = [{"type": "page", "url": "https://mms.pinduoduo.com/kefu",
                  "title": "多多客服",
                  "webSocketDebuggerUrl":
                      f"ws://127.0.0.1:{self.port}/devtools/page/fake1"}]
        else:
            d = {"error": "not found"}
        return json.dumps(d).encode()

    # ---------------- WebSocket / JSON-RPC
    def _serve_ws(self, conn: socket.socket, headers: dict, buf: bytearray) -> None:
        conn.sendall(
            ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
             "Connection: Upgrade\r\n"
             f"Sec-WebSocket-Accept: {accept_key(headers['sec-websocket-key'])}\r\n\r\n").encode())
        while not self._stop:
            try:
                op, payload, _ = read_frame(conn, buf)
            except Exception:
                return
            if op == 0x8:
                return
            if op != OP_TEXT:
                continue
            try:
                req = json.loads(payload.decode())
            except Exception:
                continue
            self.received.append(req)
            mid = req.get("id")
            method = req.get("method", "")

            if method == "Test.timeout":
                continue                      # 故意不回，用来测超时
            if method == "Test.error":
                resp = {"id": mid, "error": {"code": -32000, "message": "boom"}}
            else:
                resp = {"id": mid, "result": {"ok": True, "echo": method}}

            conn.sendall(encode_frame(json.dumps(resp).encode(), OP_TEXT, mask=False))

            # 顺便推一条事件，验证事件分发
            if method == "Network.enable":
                ev = {"method": "Network.webSocketCreated",
                      "params": {"requestId": "ws1",
                                 "url": "wss://mms.pinduoduo.com/chat/ws"}}
                conn.sendall(encode_frame(json.dumps(ev).encode(), OP_TEXT, mask=False))

    def close(self) -> None:
        self._stop = True
        try:
            self.srv.close()
        except Exception:
            pass
