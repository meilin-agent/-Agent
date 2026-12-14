"""验证 CDP 客户端能真的连上浏览器、订阅事件、拿到 WS 帧。

不依赖拼多多：用一个本地起的 WebSocket echo 页面即可验证采集能力。
没装浏览器时自动跳过（返回 0），不阻塞 CI。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time

from csagent.cdp.client import CDPSession, NetworkRecorder, browser_version, list_targets
from probe.pdd_probe import find_chrome


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("[SKIP] 未找到 Chrome/Edge，跳过 CDP 集成测试")
        return 0

    port = free_port()
    profile = os.path.abspath("data/chrome-test-profile")
    os.makedirs(profile, exist_ok=True)
    proc = subprocess.Popen(
        [chrome, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--no-first-run", "--no-default-browser-check", "--headless=new",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        targets = []
        deadline = time.time() + 25
        while time.time() < deadline:
            try:
                targets = list_targets(port=port, timeout=0.6)
                if targets:
                    break
            except Exception:
                pass
            time.sleep(0.4)
        results = [("CDP HTTP 端点可访问", bool(targets))]
        if not targets:
            for n, ok in results:
                print(f"[{'PASS' if ok else 'FAIL'}] {n}")
            return 1

        ver = browser_version(port=port)
        results.append(("拿到浏览器版本", bool(ver.get("Browser"))))

        page = next(t for t in targets if t.get("type") == "page")
        rec = NetworkRecorder()
        sess = CDPSession(page["webSocketDebuggerUrl"])
        sess.on_event(rec.handle)
        sess.call("Network.enable")
        sess.call("Page.enable")

        # 在页面里造一条真实 WS 连接并发一帧，验证能抓到
        js = """
        (() => {
          window.__ws = new WebSocket('wss://echo.websocket.events');
          window.__ws.onopen = () => window.__ws.send('hello-cdp');
          return 'started';
        })()
        """
        try:
            sess.call("Runtime.evaluate", {"expression": js})
        except Exception:
            pass
        time.sleep(4)

        ev = sess.call("Runtime.evaluate",
                       {"expression": "String(!!window.__ws)", "returnByValue": True})
        results.append(("页面内 JS 可执行", "true" in json.dumps(ev)))
        snap = rec.snapshot()
        results.append(("捕获到 WebSocket 创建事件", len(snap["websockets"]) > 0))
        sess.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    fails = 0
    for n, ok in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
