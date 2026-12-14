"""性能回归：防止用 mouseMoved 之类的高开销操作拖慢轮询。

实测教训：
  带 mouseMoved 的点击单次 5100ms（触发 hover 渲染）
  去掉后 3ms，快 1700 倍
  所以这里设硬阈值，防止回退。
"""
from __future__ import annotations

import os
import sys
import time

from csagent.cdp.client import CDPSession, list_targets

# 单轮预算（毫秒）。留足余量，但足以拦住秒级退化。
BUDGET_CYCLE_MS = 1500
BUDGET_CLICK_MS = 500


def main() -> int:
    try:
        pages = [t for t in list_targets() if t.get("type") == "page"]
    except Exception:
        print("[SKIP] 浏览器未启动，跳过性能测试")
        return 0
    t = next((p for p in pages if "chat-merchant" in p.get("url", "")), None)
    if not t:
        print("[SKIP] 未打开客服工作台，跳过性能测试")
        return 0

    from csagent.pdd import PDDWebChat
    c = PDDWebChat()
    try:
        c.connect()
    except Exception as e:
        print(f"[SKIP] 连接失败: {e}")
        return 0

    results = []
    convs = c.list_conversations()
    if not convs:
        print("[SKIP] 无会话")
        return 0
    cid = convs[0]["conv_id"]

    t0 = time.perf_counter()
    c.list_conversations()
    c.open_conversation(cid)
    c.snapshot()
    cycle_ms = (time.perf_counter() - t0) * 1000
    results.append(("单轮核心操作 < %dms" % BUDGET_CYCLE_MS,
                    cycle_ms < BUDGET_CYCLE_MS, f"{cycle_ms:.0f}ms"))

    # 切换点击（真换一个会话才有意义；这里只测已是当前会话的快速路径）
    t0 = time.perf_counter()
    c.open_conversation(cid)
    click_ms = (time.perf_counter() - t0) * 1000
    results.append(("已是当前会话时不做点击 < %dms" % BUDGET_CLICK_MS,
                    click_ms < BUDGET_CLICK_MS, f"{click_ms:.0f}ms"))

    fails = 0
    for n, ok, d in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}  ({d})")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
