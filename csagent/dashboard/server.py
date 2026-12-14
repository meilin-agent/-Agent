"""独立监控页：只读 SQLite，展示运行状态与决策流。

为什么独立而不注入页面：
- 完全不碰平台 DOM，零额外风控风险
- 数据来自落库的真实运行记录，不是"表演"
- 顺带把指标报表做出来（真实运行数据一直没有出口）

技术：纯标准库 http.server + 单文件 HTML + 2 秒轮询 JSON。
"""
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from ..store import Store
from .page import PAGE

ALIVE_WINDOW = 12.0   # 心跳超过这个秒数视为已停止


def build_state(store: Store) -> dict:
    hb = store.latest_heartbeat()
    beats = store.heartbeats(40)
    events = store.events(80)

    replied = sum(b["replied"] for b in beats)
    handoff = sum(b["handoff"] for b in beats)
    errors = sum(b["errors"] for b in beats)

    m = {"replied": replied, "handoff": handoff, "errors": errors,
         "frt_p50": None, "handoff_rate": None, "self_resolved": None}

    rows = store.rows("SELECT * FROM decisions")
    if rows:
        total = len(rows)
        ho = sum(1 for r in rows if r["handoff"])
        m["handoff_rate"] = ho / total
        m["self_resolved"] = sum(
            1 for r in rows if not r["handoff"] and r["confidence"] >= 0.55) / total
        # 生成方式分布：llm / extractive / slot / fallback
        methods: dict[str, int] = {}
        for r in rows:
            k = r.get("method") or "extractive"
            methods[k] = methods.get(k, 0) + 1
        m["methods"] = methods

    frts: list[float] = []
    for sid in [r["session_id"] for r in
                store.rows("SELECT DISTINCT session_id FROM messages")]:
        ms = store.rows(
            "SELECT sender_type, ts, recv_ts FROM messages WHERE session_id=? "
            "ORDER BY recv_ts, rowid", (sid,))
        fu = next((x for x in ms if x["sender_type"] == "user"), None)
        fr = next((x for x in ms if x["sender_type"] in ("agent", "human")), None)
        if fu and fr:
            frts.append(max(0.0, fr["ts"] - fu["recv_ts"]))
    if frts:
        s = sorted(frts)
        m["frt_p50"] = s[len(s) // 2]

    alive = bool(hb and (time.time() - hb["ts"]) < ALIVE_WINDOW)
    return {"alive": alive, "heartbeat": hb, "metrics": m,
            "events": events, "heartbeats": beats, "now": time.time()}


def make_handler(db_path: str):
    class H(BaseHTTPRequestHandler):
        # HTTP/1.0 + Connection: close：避免 keep-alive 让客户端挂住
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def _body(self, data: bytes, ctype: str, code: int = 200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            try:
                self.wfile.flush()
            except Exception:
                pass

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                return self._body(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/state":
                store = Store(db_path)
                try:
                    data = build_state(store)
                finally:
                    store.close()
                return self._body(json.dumps(data, ensure_ascii=False).encode(),
                                  "application/json; charset=utf-8")
            if path == "/health":
                return self._body(b'{"ok":true}', "application/json")
            return self._body(b"", "text/plain", 404)

    return H


def serve(db_path: str = "data/agent.db", host: str = "127.0.0.1",
          port: int = 8080) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"监控台: http://{host}:{port}   数据库: {db_path}")
    httpd.serve_forever()
