"""会话编排：把契约、幂等、接管、回复串起来。

处理顺序是有讲究的，不能随便调换：

  1. 契约校验      —— 不合格的消息根本不进系统
  2. 人工判定      —— 先看是不是人工发言，是就立刻接管（哪怕这条不回复）
  3. 幂等插入      —— msg_id 主键冲突 = 重推 = 丢弃
  4. 接管检查      —— 已接管则该会话一律不回复
  5. 只处理用户消息
  6. 生成 + 发送

为什么 2 要在 3 之前：人工发言也可能被重推，
但接管动作必须幂等且必须发生在任何回复决策之前。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .contract import Message, MsgType, Role, ValidationReport, validate
from .store import DuplicateMessage, Store


class Responder(Protocol):
    """内核接口。第一版用桩实现，后面换成 RAG。"""
    def reply(self, msg: Message, history: list[Message]) -> str | None: ...


@dataclass
class Outcome:
    """每处理一条消息的完整判定结果，测试直接断言这个。"""
    msg_id: str
    accepted: bool = False          # 是否通过契约
    duplicate: bool = False         # 是否幂等命中
    took_over: bool = False         # 是否触发了人工接管
    replied: bool = False
    skipped_reason: str | None = None
    text: str | None = None
    report: ValidationReport | None = None
    sent_ok: bool | None = None


class ConversationService:
    def __init__(self, store: Store, responder: Responder,
                 sender: Callable[[str, str, dict], dict]):
        self.store = store
        self.responder = responder
        self.sender = sender

    def handle(self, msg: Message, ctx: dict | None = None) -> Outcome:
        out = Outcome(msg_id=msg.msg_id)
        ctx = ctx or {}

        # 1) 契约门禁
        rep = validate(msg)
        out.report = rep
        if not rep.ok:
            out.skipped_reason = "contract_violation: " + rep.summary()
            return out
        out.accepted = True

        # 2) 人工接管：必须在幂等之前判断，且接管本身要可重复执行
        if msg.sender_type is Role.HUMAN:
            self.store.takeover(msg.session_id, by=msg.user_id or "human_agent")
            out.took_over = True
            self._record(msg)
            out.skipped_reason = "human_took_over"
            return out

        # 3) 幂等：msg_id 主键冲突即重推
        if not self._record(msg):
            out.duplicate = True
            out.skipped_reason = "duplicate_msg_id"
            return out

        # 4) 已接管
        sess = self.store.session(msg.session_id)
        if not sess.auto_reply:
            out.skipped_reason = f"session_taken_over_by:{sess.takeover_by or 'human'}"
            return out

        # 5) 只回用户
        if msg.sender_type is not Role.USER:
            out.skipped_reason = f"not_from_user:{msg.sender_type.value}"
            return out

        # 6) 生成 + 发送
        history = self.store.history(msg.session_id, limit=20)
        text = self.responder.reply(msg, [h for h in history if h.msg_id != msg.msg_id])
        if not text:
            out.skipped_reason = "responder_returned_none"
            return out

        res = self.sender(msg.session_id, text, ctx)
        out.sent_ok = bool(res.get("ok", True))
        out.replied = out.sent_ok
        out.text = text
        if out.replied:
            self.store.add_outbox(msg.session_id, text, kind="answer")
            # 回复也要写进 messages，否则首响时长无从计算
            self.store.insert_message(Message(
                session_id=msg.session_id,
                msg_id=f"out-{msg.msg_id}",
                content=text, ts=time.time(),
                sender_type=Role.AGENT, msg_type=MsgType.TEXT,
                user_id=msg.user_id,
            ))
            sess.turn += 1
            self.store.save_session(sess, last_ts=msg.recv_ts)
        return out

    def _record(self, msg: Message) -> bool:
        """True=新消息；False=已存在（幂等命中）。"""
        try:
            self.store.insert_message(msg)
            return True
        except DuplicateMessage:
            return False
