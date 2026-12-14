"""监控页自检：数据聚合、HTTP 服务、页面结构。"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from csagent.dashboard.server import ALIVE_WINDOW, build_state, make_handler
from csagent.store import Store

DB = "data/check_dashboard.db"


def seed():
    if os.path.exists(DB):
        os.remove(DB)
    s = Store(DB)
    for i in range(1, 6):
        s.add_heartbeat(i, 2, 1, 1 if i % 2 else 0, 0, 0, 500.0)
    s.add_event("reply", "已回复尺码问题", conv_id="c1")
    s.add_event("handoff", "转人工", conv_id="c2", level="warn")
    s.add_decision("m1", "c1", "size", 0.8, False, None, 0.9, 1.0, 5.0)
    s.add_decision("m2", "c2", "unknown", 0.2, True, "low_signal:0.1", 0.1, 0.0, 4.0)
    t = time.time() - 100
    for mid, role, off in (("u1", "user", 0), ("a1", "agent", 2.5)):
        s.conn.execute(
            "INSERT OR IGNORE INTO messages(msg_id,session_id,content,ts,sender_type,"
            "msg_type,recv_ts,user_id) VALUES(?,?,?,?,?,?,?,?)",
            (mid, "c1", "x", t + off, role, "text", t, "u"))
    s.conn.commit()
    s.close()


def main() -> int:
    seed()
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    s = Store(DB)
    st = build_state(s)
    s.close()

    ck("有 heartbeat", st["heartbeat"] is not None)
    ck("存活判定基于心跳窗口",
       st["alive"] is True, f"alive={st['alive']}")
    ck("聚合了回复数", st["metrics"]["replied"] == 3, str(st["metrics"]["replied"]))
    ck("算出了转人工率", abs(st["metrics"]["handoff_rate"] - 0.5) < 1e-6,
       str(st["metrics"]["handoff_rate"]))
    ck("算出了首响 P50", st["metrics"]["frt_p50"] is not None)
    ck("事件按时间倒序", st["events"][0]["id"] > st["events"][-1]["id"])
    ck("心跳只取最近 40 条", len(st["heartbeats"]) <= 40)

    # 空库
    empty = "data/check_dashboard_empty.db"
    if os.path.exists(empty):
        os.remove(empty)
    s2 = Store(empty)
    st2 = build_state(s2)
    s2.close()
    ck("空库不报错", st2["heartbeat"] is None and st2["events"] == [])
    ck("空库判定为未启动", st2["alive"] is False)

    # HTTP
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(DB))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    time.sleep(0.4)

    def get(path):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    try:
        code, html = get("/")
        ck("GET / 返回 200", code == 200)
        ck("页面含标题", "客服 Agent 监控台" in html)
        ck("页面含三个区块", all(k in html for k in ('id="cards"', 'id="events"', 'id="beats"')))
        ck("页面自动刷新", "setInterval(tick,2000)" in html)
        code, api = get("/api/state")
        d = json.loads(api)
        ck("API 返回 JSON", code == 200 and "metrics" in d)
        try:
            get("/nope")
            ck("未知路径 404", False, "没有返回 404")
        except urllib.error.HTTPError as e:
            ck("未知路径 404", e.code == 404, str(e.code))
    except Exception as e:
        ck("HTTP 请求成功", False, str(e))
    finally:
        httpd.shutdown()

    fails = 0
    for n, ok, det in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({det})" if det and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
