"""两段式回复：先发确认语，再发正式答案。

为什么要拆：LLM 生成（1-3s）是首响时长的绝对主导项。
把"首响"和"完整答案"解耦后，首响不再受模型延迟影响，
这两个指标可以分开考核——这正是真人客服的做法。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .agent import Agent, Reply


@dataclass
class TwoPhaseResult:
    ack_sent: bool
    ack_latency_ms: float
    answer: Reply | None
    answer_latency_ms: float
    total_latency_ms: float


# 确认语要短、无信息量、不承诺任何具体内容
ACK_TEXTS = (
    "稍等，我帮您查一下～",
    "收到，马上为您确认～",
    "好的，请稍等～",
)


class TwoPhaseResponder:
    def __init__(self, agent: Agent, send: Callable[[str, str], None],
                 ack: str = ACK_TEXTS[0], enable_ack: bool = True):
        self.agent = agent
        self.send = send
        self.ack = ack
        self.enable_ack = enable_ack

    def handle(self, session_id: str, text: str, **kw) -> TwoPhaseResult:
        t0 = time.perf_counter()
        ack_ok = False
        ack_ms = 0.0

        # 先判断要不要回执：只在会消耗时间的路径上才发
        # （硬转人工是瞬时的，不需要回执）
        if self.enable_ack:
            ack_ok = True
            self.send(session_id, self.ack)
            ack_ms = (time.perf_counter() - t0) * 1000

        r = self.agent.reply(text, **kw)
        answer_ms = (time.perf_counter() - t0) * 1000

        # 回执已经发过了，答案就别重复"稍等"
        final = r.text
        if ack_ok and r.handoff and final.strip().startswith("这个问题我帮您转接"):
            final = "已为您转接人工客服，请稍候～"
        self.send(session_id, final)
        total_ms = (time.perf_counter() - t0) * 1000

        return TwoPhaseResult(ack_ok, ack_ms, r, answer_ms, total_ms)
