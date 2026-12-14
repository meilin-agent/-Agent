"""假渠道：不连任何平台，按剧本灌消息，并记录所有"发送"。

真实渠道有的坏行为，这里都能复现：
- 同一条消息重推（网络重试/断线补偿）
- 用户连发两条相同文本（msg_id 不同）
- 人工客服发言（用于接管检测）
- 字段缺失（用于契约门禁）
- 平台时钟与本地时钟有偏差
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..contract import Message, MsgType, Role


@dataclass
class ScriptedEvent:
    """剧本里的一步。at_ms 是相对剧本开始的偏移，用来验证时间相关逻辑。"""
    at_ms: int
    message: Message | None = None
    note: str = ""
    expect_reply: bool | None = None    # 供测试断言
    expect_ok: bool | None = None       # 契约是否应当通过


class FakeChannel:
    """实现契约里的 ChannelAdapter 协议（parse / send）。"""

    kind = "fake"

    def __init__(self, clock_offset_s: float = 0.0):
        self.sent: list[dict[str, Any]] = []
        self.clock_offset_s = clock_offset_s
        self._ids = itertools.count(1)

    # ---------------- 构造消息（工厂，供剧本使用）
    def make(self, text: str, *, session_id: str = "s1", sender: Role = Role.USER,
             msg_id: str | None = None, msg_type: MsgType = MsgType.TEXT,
             ts: float | None = None, user_id: str = "u1") -> Message:
        """ts 用"平台时钟"= 本地时间 + 偏移，模拟网关/平台时间差。"""
        return Message(
            session_id=session_id,
            msg_id=msg_id if msg_id is not None else f"m{next(self._ids)}",
            content=text,
            ts=(ts if ts is not None else time.time() + self.clock_offset_s),
            sender_type=sender,
            msg_type=msg_type,
            user_id=user_id,
        )

    # ---------------- 协议实现
    def parse(self, raw: dict[str, Any]) -> Message | None:
        """假渠道的 raw 就是 Message 本身；真实渠道这里做字段映射。"""
        return raw.get("message")

    def send(self, session_id: str, text: str, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        rec = {"session_id": session_id, "text": text, "ts": time.time(),
               "seq": len(self.sent) + 1, "ctx": ctx or {}}
        self.sent.append(rec)
        return {"ok": True, "record": rec}

    # ---------------- 测试辅助
    def reset(self) -> None:
        self.sent.clear()

    def texts(self) -> list[str]:
        return [s["text"] for s in self.sent]

    def count(self) -> int:
        return len(self.sent)


class Script:
    """剧本容器：一串按时间排列的事件。"""

    def __init__(self):
        self.events: list[ScriptedEvent] = []
        self._ch = FakeChannel()

    @property
    def channel(self) -> FakeChannel:
        return self._ch

    def add(self, at_ms: int, text: str, *, expect_reply: bool | None = None,
            expect_ok: bool | None = None, note: str = "", **kw) -> ScriptedEvent:
        m = self._ch.make(text, **kw)
        ev = ScriptedEvent(at_ms=at_ms, message=m, note=note,
                           expect_reply=expect_reply, expect_ok=expect_ok)
        self.events.append(ev)
        return ev

    def replay(self, at_ms: int, ev: ScriptedEvent) -> ScriptedEvent:
        """把已有事件原样再放一次：msg_id 不变 = 平台重推。"""
        clone = ScriptedEvent(at_ms=at_ms, message=ev.message, note=f"重推: {ev.note}",
                              expect_reply=False, expect_ok=ev.expect_ok)
        self.events.append(clone)
        return clone
