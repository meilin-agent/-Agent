"""用假 CDP 服务端验证 CDPSession 的真实行为。

覆盖之前完全没测过的路径：
- HTTP 发现（/json/version, /json/list）
- WS 握手后 JSON-RPC 请求/响应配对
- 并发请求的 id 不能串
- 错误响应要抛异常，不能静默
- 超时要抛异常，不能永久挂住
- 事件推送要分发到 handler
"""
from __future__ import annotations

import sys
import threading
import time

from csagent.cdp.client import CDPError, CDPSession, browser_version, list_targets
from tests.fake_cdp_server import FakeCDPServer


def main() -> int:
    srv = FakeCDPServer()
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    try:
        # 1) HTTP 发现
        targets = list_targets(port=srv.port, timeout=3)
        check("list_targets 返回目标", len(targets) >= 1,
              f"got {len(targets)}")
        check("目标带 webSocketDebuggerUrl",
              bool(targets and targets[0].get("webSocketDebuggerUrl")))
        ver = browser_version(port=srv.port)
        check("browser_version 可读", ver.get("Browser") == "FakeCDP/1.0",
              str(ver.get("Browser")))

        # 2) 连接 + 基本调用
        sess = CDPSession(targets[0]["webSocketDebuggerUrl"])
        r = sess.call("Network.enable", timeout=3)
        check("call 返回 result", r.get("ok") is True, str(r))

        # 3) 请求体正确送达
        sent = [x for x in srv.received if x.get("method") == "Network.enable"]
        check("服务端收到请求", len(sent) == 1)
        check("请求带 id", "id" in (sent[0] if sent else {}))

        # 4) 事件分发
        events = []
        sess.on_event(lambda m, p: events.append(m))
        sess.call("Network.enable", timeout=3)
        time.sleep(0.3)
        check("事件被分发到 handler", "Network.webSocketCreated" in events,
              str(events))

        # 5) 并发：id 不能串
        outs: dict[int, object] = {}

        def worker(i: int) -> None:
            try:
                outs[i] = sess.call("Test.echo", {"n": i}, timeout=3)
            except Exception as e:
                outs[i] = e

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        ok_conc = all(isinstance(outs[i], dict) and outs[i].get("echo") == "Test.echo"
                      for i in range(8))
        check("8 路并发请求全部正确配对", ok_conc,
              str({k: type(v).__name__ for k, v in outs.items()}))

        # 6) 错误响应必须抛异常
        try:
            sess.call("Test.error", timeout=3)
            check("错误响应抛出 CDPError", False, "没有抛异常")
        except CDPError as e:
            check("错误响应抛出 CDPError", "boom" in str(e), str(e))

        # 7) 超时必须抛出，不能挂死
        t0 = time.time()
        try:
            sess.call("Test.timeout", timeout=1.0)
            check("超时抛 CDPError", False, "没有抛异常")
        except CDPError:
            elapsed = time.time() - t0
            check("超时在 ~1s 内抛出", 0.8 < elapsed < 2.0, f"{elapsed:.2f}s")

        # 8) 超时后连接仍可用（pending 表没泄漏）
        r2 = sess.call("Network.enable", timeout=3)
        check("超时后连接仍可用", r2.get("ok") is True, str(r2))

        sess.close()
    finally:
        srv.close()

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        extra = f"  ({detail})" if detail and not ok else ""
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{extra}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
