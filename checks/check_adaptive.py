"""自适应轮询间隔自检。

为什么需要：
  固定 1 秒间隔在空闲时会白白产生 3600 次/小时的请求与 DOM 读取。
  自适应：有待回复时保持高频（首响快），连续空闲后退避（省资源）。

断言：
1. 有 new_msgs 时用 interval（快）
2. 连续空闲达阈值后用 idle_interval（慢）
3. 一旦又有新消息，立刻回到快间隔
"""
from __future__ import annotations

import sys

from csagent.poller import PollConfig


class Sim:
    """复刻 poller.run() 里的间隔决策逻辑。"""

    def __init__(self, cfg: PollConfig):
        self.cfg = cfg
        self.idle_streak = 0

    def wait_after(self, new_msgs: int) -> float:
        if new_msgs > 0:
            self.idle_streak = 0
            return self.cfg.interval
        self.idle_streak += 1
        return (self.cfg.idle_interval
                if self.idle_streak >= self.cfg.idle_after
                else self.cfg.interval)


def main() -> int:
    cfg = PollConfig(interval=1.0, idle_interval=5.0, idle_after=10)
    sim = Sim(cfg)
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    # 1) 有新消息 -> 快
    ck("有新消息用快间隔", sim.wait_after(1) == 1.0, str(sim.wait_after(1)))

    # 2) 连续空闲未达阈值 -> 仍快
    sim = Sim(cfg)
    waits = [sim.wait_after(0) for _ in range(9)]
    ck("空闲9轮仍为快间隔", all(w == 1.0 for w in waits), str(waits[-1]))

    # 3) 第10轮起 -> 慢
    w10 = sim.wait_after(0)
    ck("空闲第10轮退避", w10 == 5.0, str(w10))

    # 4) 再来新消息 -> 立刻回到快
    w = sim.wait_after(1)
    ck("新消息后回到快间隔", w == 1.0, str(w))
    ck("idle_streak 被重置", sim.idle_streak == 0, str(sim.idle_streak))

    # 5) 配置默认值合理
    d = PollConfig()
    ck("默认 interval=1.0", d.interval == 1.0, str(d.interval))
    ck("默认 idle 大于 interval", d.idle_interval > d.interval,
       f"{d.idle_interval} vs {d.interval}")

    # 6) key 里包含两个间隔，便于埋点区分
    ck("配置 key 可追溯", "idle" in d.key(), d.key())

    fails = 0
    for n, ok, det in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({det})" if det and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
