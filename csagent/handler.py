"""把 Agent 接到编排层，并记录指标所需的事实。

与 service.ConversationService 的分工：
  service  负责渠道语义（幂等、接管、该不该回）
  handler  负责业务语义（调用 Agent、记录决策、测量延迟）
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .agent import Agent, Policy, Reply
from .contract import Message
from .store import Store


@dataclass
class Handled:
    reply: Reply
    latency_ms: float


class AgentHandler:
    """给 ConversationService 用的 responder：实现 reply(msg, history)。"""

    def __init__(self, agent: Agent, store: Store):
        self.agent = agent
        self.store = store
        self._unresolved: dict[str, int] = {}

    def reply(self, msg: Message, history: list[Message]) -> str | None:
        t0 = time.perf_counter()
        past = [h.content for h in history if h.sender_type.value == "user"]
        r = self.agent.reply(msg.content,
                             unresolved_turns=self._unresolved.get(msg.session_id, 0),
                             history=past)
        latency = (time.perf_counter() - t0) * 1000

        self.store.add_decision(
            msg_id=msg.msg_id, session_id=msg.session_id,
            intent=r.intent, confidence=r.confidence,
            handoff=r.handoff, handoff_reason=r.handoff_reason,
            signal=float(r.trace.get("signal") or 0.0),
            grounding=float(r.trace.get("grounding") or 0.0),
            latency_ms=latency,
        )

        if r.handoff:
            self._unresolved[msg.session_id] = 0
        else:
            self._unresolved[msg.session_id] = self._unresolved.get(msg.session_id, 0) + 1
        return r.text
