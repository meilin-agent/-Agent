"""自动发送策略：哪些回复可以直接发，哪些必须人工点一下。

移植自同类项目的 8 道闸设计，但整体调性改成与本项目一致：
**默认不自动发**。客服场景答错的代价远大于慢几分钟，
所以这里的默认值是"生成草稿 + 人工确认"，自动发送是要显式开启的能力。

设计要点：
1. 每道闸都必须给出**中文人话原因**，并透传到界面。
   "为什么这条没自动发"是运营最常问的问题，让他看日志等于没解决。
2. 顺序即优先级，先命中者生效——和 agent.py 的转人工判定保持同一套思路。
3. 限流分三层：会话冷却（防连发）、全局每分钟（防风控峰值）、单日总量（防爆量）。
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass

from .store import Store

# 只清理"我们自己生成"的内部记号，不做激进改写
_NOTE_RE = re.compile(r"[（(]\s*注\s*[:：].*?[）)]", re.S)
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def sanitize_reply(text: str, max_chars: int = 480) -> str:
    """出站前清理：去掉 Markdown 粗体与内部备注，压掉多余空行。"""
    cleaned = (text or "").replace("\r", "")
    cleaned = _MD_BOLD_RE.sub(r"\1", cleaned)
    cleaned = _NOTE_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned)
    cleaned = cleaned.strip()
    if max_chars and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars - 1].rstrip() + "…"
    return cleaned


def prepend_ai_intro(reply: str, intro: str, max_chars: int = 480) -> str:
    """首次自动回复前加 AI 身份声明。

    为什么必须有：买家有权知道对面不是真人；平台也要求导流与身份透明。
    已在文本里出现就不重复加，避免同一会话越叠越长。
    """
    clean_intro = (intro or "").strip()
    clean_reply = (reply or "").strip()
    if not clean_intro or not clean_reply:
        return sanitize_reply(clean_reply, max_chars)
    if clean_intro in clean_reply or "AI客服" in clean_reply or "AI智能客服" in clean_reply:
        return sanitize_reply(clean_reply, max_chars)
    return sanitize_reply(f"{clean_intro} {clean_reply}", max_chars)


_HANDOFF_REQ_RE = re.compile(
    r"(转人工|找人工|要人工|人工客服|真人客服|人工服务|人工接待|叫人工|来个人工|转真人)")


def is_manual_handoff_request(text: str) -> bool:
    """买家是否主动要求转人工。

    裸词"人工/真人/客服"也算——买家只打两个字时也是明确意图。
    """
    t = re.sub(r"[\s?？!！.。,，~～…]+", "", text or "")
    if not t:
        return False
    if t in {"人工", "真人", "客服"}:
        return True
    return bool(_HANDOFF_REQ_RE.search(t))


@dataclass
class SendDecision:
    """发送判定结果。action ∈ send | pending。"""
    action: str
    reason: str = ""

    @property
    def should_send(self) -> bool:
        return self.action == "send"

    def to_dict(self) -> dict:
        return {"action": self.action, "reason": self.reason}


@dataclass
class SendConfig:
    """发送闸门参数。默认值刻意保守。"""
    auto_send: bool = False        # 默认人工确认；开启才自动发
    min_confidence: float = 0.55   # 自动发送的置信度门槛（高于转人工阈值）
    conv_cooldown_sec: int = 8     # 同一会话两次自动发送的最小间隔
    rate_per_min: int = 6          # 全局每分钟上限
    daily_limit: int = 500         # 单日上限
    max_reply_chars: int = 480
    ai_intro_enabled: bool = True
    ai_intro_text: str = "【AI智能客服】您好，我是店铺AI客服，如需人工服务请回复「转人工」。"
    handoff_ack_text: str = "亲您好，已为您呼叫人工客服，请稍等片刻，马上由真人客服为您接待～"
    # 允许自动发送的意图白名单；空集合表示不限制
    allowed_intents: tuple[str, ...] = (
        "logistics", "shipment", "size", "policy", "promotion", "product",
        "after_sales", "greeting",
    )

    def key(self) -> str:
        return (f"auto={int(self.auto_send)}|conf={self.min_confidence:.2f}"
                f"|cool={self.conv_cooldown_sec}|rate={self.rate_per_min}"
                f"|day={self.daily_limit}")


class SendPolicy:
    """发送闸门。有状态（滑动窗口限流），每个进程一份。"""

    def __init__(self, cfg: SendConfig | None = None):
        self.cfg = cfg or SendConfig()
        self._sent: deque[float] = deque(maxlen=400)

    def check(self, result: dict, *, conv_id: str, store: Store,
              now: float | None = None) -> SendDecision:
        """返回是否可自动发送。result 是 Agent 的 Reply 序列化结果。"""
        now = now or time.time()
        cfg = self.cfg

        reply = (result.get("reply") or result.get("text") or "").strip()
        if not reply:
            return SendDecision("pending", "回复为空")

        if result.get("handoff"):
            reason = result.get("handoff_reason") or ""
            return SendDecision("pending", f"建议转人工：{reason}".strip())

        guard = (result.get("guard") or {})
        violations = guard.get("violations") or []
        if violations:
            return SendDecision("pending", "触发护栏：" + "、".join(violations[:2]))

        intent = str(result.get("intent") or "")
        if cfg.allowed_intents and intent not in cfg.allowed_intents:
            return SendDecision("pending", f"意图「{intent or '-'}」不在自动发送白名单")

        confidence = float(result.get("confidence") or 0.0)
        if confidence < cfg.min_confidence:
            return SendDecision(
                "pending", f"置信度 {confidence:.2f} 低于自动发送门槛 {cfg.min_confidence:.2f}")

        # 会话级状态：人工接管 / 转人工锁定优先于一切
        state = store.conv_state(conv_id)
        if state.get("handoff_active"):
            reason = state.get("handoff_reason") or "等待点击「AI托管」恢复"
            return SendDecision("pending", f"人工接待中（{reason}）")
        if state.get("human_takeover_until") and \
                float(state["human_takeover_until"]) > now:
            return SendDecision("pending", "人工正在接管该会话")

        # 总开关放在状态检查之后：这样即使关了自动发送，
        # 界面仍然能拿到"为什么不能发"的准确原因。
        if not cfg.auto_send:
            return SendDecision("pending", "人工确认模式（未开启自动发送）")

        last_sent = state.get("last_sent_at")
        if last_sent and (now - float(last_sent)) < cfg.conv_cooldown_sec:
            left = int(cfg.conv_cooldown_sec - (now - float(last_sent)))
            return SendDecision("pending", f"会话冷却中（还需 {left}s）")

        self._prune(now)
        if len(self._sent) >= cfg.rate_per_min:
            return SendDecision("pending", f"全局限速（每分钟 {cfg.rate_per_min} 条）")

        day_start = now - (now % 86400)
        if store.count_sent_since(day_start) >= cfg.daily_limit:
            return SendDecision("pending", f"已达当日发送上限 {cfg.daily_limit} 条")

        return SendDecision("send", "")

    def record_send(self, now: float | None = None) -> None:
        self._sent.append(now or time.time())

    def _prune(self, now: float) -> None:
        cutoff = now - 60
        while self._sent and self._sent[0] < cutoff:
            self._sent.popleft()
