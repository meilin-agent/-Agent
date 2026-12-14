"""网页版客服渠道（CDP）：把 WebSocket 帧映射成统一 Message。

关键设计：字段映射完全可配置。
不同平台（拼多多/淘宝/抖店）的帧结构不同，但语义只有那六件事。
把"怎么取值"抽成 FieldSpec，换平台只改配置，不改代码。

这是唯一诚实的做法：真实字段名不能靠猜，
只能由探针（probe/pdd_probe.py）读出来后填进配置。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..contract import Message, MsgType, Role, validate


@dataclass
class FieldSpec:
    """一个字段的取值规则。

    paths: 候选路径列表，按顺序尝试，取第一个非空值。
           支持点号嵌套，如 "data.message.id"。
    keys:  当 paths 没命中时，按这些 key 名在整棵 JSON 树里递归查找。
           探针给出的 key 往往不告诉你嵌套层级，这个兜底能省掉大量试错。
    """
    paths: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    default: Any = None


@dataclass
class MessageMapping:
    """平台帧 -> 统一 Message 的映射配置。"""
    msg_id: FieldSpec
    session_id: FieldSpec
    content: FieldSpec
    ts: FieldSpec
    sender_type: FieldSpec
    msg_type: FieldSpec = field(default_factory=FieldSpec)
    # 判定规则
    user_sender_values: list[Any] = field(default_factory=lambda: [1, "user", "buyer", "customer"])
    agent_sender_values: list[Any] = field(default_factory=lambda: [2, "agent", "seller", "kefu"])
    human_sender_values: list[Any] = field(default_factory=lambda: [3, "human", "staff"])
    # auto: 按数值大小判断（10 位=秒，13 位=毫秒）；ms/s 为强制指定。
    # 默认 auto 是对的做法——写死 ms 会把秒级时间戳缩小 1000 倍。
    ts_unit: str = "auto"
    # 只保留匹配这些条件的帧（其余视为心跳/ack）
    frame_filter: str | None = None   # 子串匹配原始 payload


def dig(obj: Any, path: str) -> Any:
    """按点号路径取值，取不到返回 None。"""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def find_key(obj: Any, keys: set[str], max_depth: int = 6) -> Any:
    """在 JSON 树里递归找第一个匹配的 key（广度优先，浅层优先）。"""
    queue: list[tuple[Any, int]] = [(obj, 0)]
    while queue:
        cur, depth = queue.pop(0)
        if depth > max_depth:
            continue
        if isinstance(cur, dict):
            for k, v in cur.items():
                # 只接受标量：命中 "body" 这种容器没有意义
                if k in keys and isinstance(v, (str, int, float)):
                    return v
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    queue.append((v, depth + 1))
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    queue.append((v, depth + 1))
    return None


def first_of(obj: Any, spec: FieldSpec) -> Any:
    for p in spec.paths:
        v = dig(obj, p)
        if v is not None and v != "":
            return v
    if spec.keys:
        v = find_key(obj, set(spec.keys))
        if v is not None and v != "":
            return v
    return spec.default


def to_role(value: Any, mapping: MessageMapping) -> Role | None:
    """把平台侧的发送者标识映射成角色。未知返回 None（宁可丢弃，不可猜错）。"""
    if value is None:
        return None
    for v in mapping.user_sender_values:
        if value == v or str(value).lower() == str(v).lower():
            return Role.USER
    for v in mapping.agent_sender_values:
        if value == v or str(value).lower() == str(v).lower():
            return Role.AGENT
    for v in mapping.human_sender_values:
        if value == v or str(value).lower() == str(v).lower():
            return Role.HUMAN
    return None


class WebChatAdapter:
    """网页版客服渠道。读走 WebSocket 帧，写走 DOM（由注入的 sender 完成）。"""

    kind = "webchat"

    def __init__(self, mapping: MessageMapping,
                 sender: Callable[[str, str], dict] | None = None,
                 strict: bool = True):
        self.mapping = mapping
        self.sender = sender
        self.strict = strict
        # 统计：诊断用，能看出丢弃了多少帧
        self.stats = {"frames": 0, "filtered": 0, "parsed": 0,
                      "bad_json": 0, "no_role": 0, "invalid": 0}

    # ---------------- 读
    def parse(self, payload: str) -> Message | None:
        self.stats["frames"] += 1
        m = self.mapping

        if m.frame_filter and m.frame_filter not in payload:
            self.stats["filtered"] += 1
            return None
        try:
            obj = json.loads(payload)
        except Exception:
            self.stats["bad_json"] += 1
            return None

        role = to_role(first_of(obj, m.sender_type), m)
        if role is None:
            # 宁可丢弃也不猜：猜错会导致和人工客服抢话
            self.stats["no_role"] += 1
            return None

        ts_raw = first_of(obj, m.ts)
        ts = _to_ts(ts_raw, m.ts_unit)

        content = _to_text(first_of(obj, m.content), obj)

        msg = Message(
            session_id=str(first_of(obj, m.session_id) or ""),
            msg_id=str(first_of(obj, m.msg_id) or ""),
            content=content,
            ts=ts,
            sender_type=role,
            msg_type=_to_msgtype(first_of(obj, m.msg_type), role),
            user_id=str(first_of(obj, m.sender_type) or ""),
            meta={"raw_keys": sorted(obj.keys()) if isinstance(obj, dict) else []},
            raw=obj if isinstance(obj, dict) else {},
        )

        rep = validate(msg)
        if not rep.ok:
            self.stats["invalid"] += 1
            if self.strict:
                return None
        self.stats["parsed"] += 1
        return msg

    # ---------------- 写
    def send(self, session_id: str, text: str, ctx: dict | None = None) -> dict[str, Any]:
        if self.sender is None:
            return {"ok": False, "error": "no_sender_configured"}
        return self.sender(session_id, text)


_TEXT_KEYS = ("text", "content", "msg", "message", "body")


def _to_text(raw: Any, obj: Any) -> str:
    """把可能是容器的内容字段压成文本。"""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, (int, float)):
        return str(raw)
    # 容器：在里面找 text/content
    from .webchat import find_key  # 自引用安全
    for k in ("text", "content", "msg"):
        v = find_key(obj, {k})
        if isinstance(v, str):
            return v
    return ""


SECONDS_UNTIL_2286 = 1e10   # 10 位以内的 Unix 时间戳必然是秒


def _to_ts(raw: Any, unit: str = "auto") -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return time.time()
    if unit == "ms":
        return v / 1000.0
    if unit == "s":
        return v
    # auto：毫秒时间戳现在是 13 位（1.7e12），秒是 10 位（1.7e9）
    return v / 1000.0 if v >= SECONDS_UNTIL_2286 else v


def _to_msgtype(raw: Any, role: Role) -> MsgType:
    if raw is None:
        return MsgType.TEXT
    s = str(raw).lower()
    if s in ("1", "text", "txt"):
        return MsgType.TEXT
    if s in ("2", "image", "img", "pic"):
        return MsgType.IMAGE
    if s in ("3", "voice", "audio", "video"):
        return MsgType.VOICE
    if s in ("4", "card", "order", "goods", "product"):
        return MsgType.CARD
    return MsgType.UNKNOWN
