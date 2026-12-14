"""端到端：假渠道灌会话 -> Agent 应答 -> 计算指标。

验证点：
- 指标能算出来且数值合理
- 转人工会话被正确归类
- 首响时长不是 0 也不是天文数字
"""
from __future__ import annotations

import os
import sys
import time

from csagent.agent import Agent
from csagent.channels.fake import FakeChannel
from csagent.contract import Role
from csagent.handler import AgentHandler
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs
from csagent.metrics import compute
from csagent.service import ConversationService
from csagent.store import Store

DB = "data/check_metrics.db"
SESSIONS = [
    (["多久发货", "包邮吗"], []),
    (["我165 50kg穿哪个码"], []),
    (["支持七天无理由吗", "退款多久到账"], []),
    (["满300减50和店铺券能叠加吗"], []),
    (["面料是什么材质", "怎么洗"], []),
    (["你们老板是谁"], ["handoff"]),
    (["我要投诉"], ["handoff"]),
    (["今天天气怎么样"], ["handoff"]),
]


def main() -> int:
    if os.path.exists(DB):
        os.remove(DB)
    store = Store(DB)
    kb = KnowledgeBase(load_docs("data/kb"))
    agent = Agent(kb, RetrievalConfig())
    handler = AgentHandler(agent, store)
    ch = FakeChannel()
    svc = ConversationService(store, handler, ch.send)

    for i, (qs, expect) in enumerate(SESSIONS):
        sid = f"s{i}"
        for j, q in enumerate(qs):
            m = ch.make(q, session_id=sid, msg_id=f"{sid}-m{j}")
            m.recv_ts = m.ts
            svc.handle(m)
            time.sleep(0.002)

    met = compute(store)
    print(met.format())
    print()
    decisions = {d["session_id"]: d for d in store.decisions()}

    checks = []
    checks.append(("会话数正确", met.sessions == len(SESSIONS)))
    checks.append(("转人工率 = 3/8", abs(met.handoff_rate - 3 / 8) < 1e-6))
    checks.append(("所有会话都有回复", met.unanswered_rate == 0.0))
    checks.append(("首响 P50 为正数", (met.frt_p50_ms or 0) > 0))
    checks.append(("首响 P50 小于 1 秒", (met.frt_p50_ms or 1e9) < 1000))
    checks.append(("自助解决率在 0-1 之间", 0 <= met.self_resolved_rate <= 1))
    checks.append(("转人工原因为 hard_handoff", "hard_handoff" in met.handoff_reasons))
    for i, (_, expect) in enumerate(SESSIONS):
        if expect:
            d = decisions.get(f"s{i}")
            ok = bool(d and d["handoff"])
            checks.append((f"会话 s{i} 应转人工", ok))
        else:
            d = decisions.get(f"s{i}")
            ok = bool(d and not d["handoff"])
            checks.append((f"会话 s{i} 不应转人工", ok))

    fails = 0
    for n, ok in checks:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}")
    print(f"\n{len(checks)-fails}/{len(checks)} passed")
    store.close()
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
