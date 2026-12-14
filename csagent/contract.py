"""渠道契约：全系统唯一的数据事实。

任何渠道（网页版 CDP / 桌面 UIA / 飞书 / 自建 H5 / 测试桩）
都必须产出 Message。门禁在 validate()：
字段缺失 -> 该渠道判定为不合格，不允许进内核。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol


class Role(str, Enum):
    USER = "user"
    AGENT = "agent"      # 本系统发的
    HUMAN = "human"      # 人工客服发的（用于接管检测）
    SYSTEM = "system"


class MsgType(str, Enum):
    TEXT = "text"
    IMAGE = "image"
    VOICE = "voice"
    CARD = "card"        # 订单卡/商品卡
    UNKNOWN = "unknown"


class Severity(str, Enum):
    HARD = "hard"        # 缺了就不可用
    SOFT = "soft"        # 缺了降级但可用


@dataclass(frozen=True)
class Field:
    name: str
    severity: Severity
    why: str


# 这张表就是渠道的验收标准，也是文档里的"数据模型"那一节
REQUIRED_FIELDS = (
    Field("session_id", Severity.HARD, "无它无法关联多轮上下文"),
    Field("msg_id", Severity.HARD, "无它无法去重，必然重复回复"),
    Field("content", Severity.HARD, "消息正文"),
    Field("ts", Severity.HARD, "首响时长必须以平台时钟为准"),
    Field("sender_type", Severity.HARD, "分不清用户/人工会与人工客服抢话"),
    Field("msg_type", Severity.SOFT, "图片/语音/卡片需走不同分支"),
)

# 哨兵：区分"字段缺失"和"字段存在但为空字符串"
_MISSING = object()


@dataclass
class Message:
    session_id: str
    msg_id: str
    content: str
    ts: float                      # 平台时间戳（秒）
    sender_type: Role
    msg_type: MsgType = MsgType.TEXT
    recv_ts: float = field(default_factory=time.time)   # 本地落库时间
    user_id: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    # 渠道给不出真实值时留空，由 validate 抓出来，而不是在这里编一个
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_from_user(self) -> bool:
        return self.sender_type is Role.USER

    @property
    def gateway_latency_ms(self) -> float:
        """网关延迟：平台发出 -> 本地收到。衡量渠道质量的关键指标。"""
        return max(0.0, (self.recv_ts - self.ts) * 1000)

    def to_row(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id, "msg_id": self.msg_id,
            "content": self.content, "ts": self.ts,
            "sender_type": self.sender_type.value, "msg_type": self.msg_type.value,
            "recv_ts": self.recv_ts, "user_id": self.user_id,
        }


@dataclass
class ValidationIssue:
    field: str
    severity: Severity
    reason: str


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def hard_failures(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity is Severity.HARD]

    @property
    def ok(self) -> bool:
        return not self.hard_failures

    @property
    def degraded(self) -> bool:
        return bool([i for i in self.issues if i.severity is Severity.SOFT])

    def summary(self) -> str:
        if not self.issues:
            return "OK"
        parts = [f"{i.field}({i.severity.value}): {i.reason}" for i in self.issues]
        return "; ".join(parts)


def validate(msg: Message) -> ValidationReport:
    """逐字段检查。缺失的判定要严格：None 和空串都算缺失。"""
    rep = ValidationReport()
    checks = {
        "session_id": msg.session_id,
        "msg_id": msg.msg_id,
        "content": msg.content,
        "ts": msg.ts,
        "sender_type": msg.sender_type,
        "msg_type": msg.msg_type,
    }
    for f in REQUIRED_FIELDS:
        v = checks.get(f.name, _MISSING)
        if v is _MISSING or v is None or (isinstance(v, str) and not v.strip()):
            rep.issues.append(ValidationIssue(f.name, f.severity, f.why))
        elif f.name == "ts" and not (isinstance(v, (int, float)) and v > 0):
            rep.issues.append(ValidationIssue(f.name, f.severity, "时间戳非正数"))
    # 类型未知：不论谁发的都要报出来。按文本兜底处理，但必须可见。
    if msg.msg_type is MsgType.UNKNOWN:
        rep.issues.append(ValidationIssue(
            "msg_type", Severity.SOFT, "类型未知，按纯文本兜底，可能丢失图片/卡片信息"))
    return rep


class ChannelAdapter(Protocol):
    """所有渠道实现这三个方法，内核只依赖这个协议。

    parse   : 渠道原始报文 -> Message
    send    : 发送一条回复（读走网络、写走 UI，是最脆弱的一环）
    kind    : 渠道标识，用于埋点分组
    """

    kind: str

    def parse(self, raw: dict[str, Any]) -> Message | None: ...

    def send(self, session_id: str, text: str, ctx: dict[str, Any]) -> dict[str, Any]: ...
