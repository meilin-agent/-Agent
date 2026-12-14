"""指标定义。口径写死在这里，改口径等于改结论。

1) 首响时长 (FRT)
   同一会话内：第一条用户消息的 recv_ts -> 第一条 agent/human 消息的 ts。
   用 recv_ts 而非平台 ts：排队和网关延迟都是真实体验的一部分。
   分母是有回复的会话；未回复的单独统计 unanswered_rate。

2) 转人工率
   分子：被判定转人工的会话数（任一轮 handoff=1）。
   分母：全部有效会话数。按会话而非消息，因为一次转人工后整段都归人工。

3) 自助解决率
   会话未转人工 且 至少有一轮成功应答（handoff=0），
   且置信度不低于阈值。
   这是"判定口径"；用户显式致谢属于"严格口径"，需要反馈信号，
   当前假渠道没有真实用户反馈，因此只报判定口径，并明确标注。
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from .store import Store


@dataclass
class Metrics:
    sessions: int = 0
    messages: int = 0
    answered_sessions: int = 0
    handoff_sessions: int = 0
    handoff_rate: float = 0.0
    unresolved_rate: float = 0.0
    self_resolved_rate: float = 0.0
    unanswered_rate: float = 0.0
    frt_p50_ms: float | None = None
    frt_p95_ms: float | None = None
    agent_latency_p50_ms: float | None = None
    agent_latency_p95_ms: float | None = None
    avg_confidence: float = 0.0
    avg_signal: float = 0.0
    handoff_reasons: dict[str, int] = field(default_factory=dict)
    intent_dist: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        for k, v in list(d.items()):
            if isinstance(v, float):
                d[k] = round(v, 4)
        return d

    def format(self) -> str:
        def ms(x):
            return "-" if x is None else f"{x:.1f}ms"
        lines = [
            f"会话数           {self.sessions}",
            f"消息数           {self.messages}",
            f"有回复会话       {self.answered_sessions}",
            f"未回复会话占比   {self.unanswered_rate:.2%}",
            f"转人工率         {self.handoff_rate:.2%}",
            f"自助解决率(判定) {self.self_resolved_rate:.2%}",
            f"首响 P50 / P95   {ms(self.frt_p50_ms)} / {ms(self.frt_p95_ms)}",
            f"Agent 处理 P50/P95 {ms(self.agent_latency_p50_ms)} / {ms(self.agent_latency_p95_ms)}",
            f"平均置信度       {self.avg_confidence:.3f}",
            f"平均检索信号     {self.avg_signal:.3f}",
            f"转人工原因       {self.handoff_reasons}",
            f"意图分布         {self.intent_dist}",
        ]
        return "\n".join(lines)


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = max(0, min(len(s) - 1, int(round(p / 100 * (len(s) - 1)))))
    return s[k]


def compute(store: Store, resolved_conf: float = 0.55) -> Metrics:
    m = Metrics()
    sessions = {r["session_id"] for r in store.rows("SELECT DISTINCT session_id FROM messages")}
    m.sessions = len(sessions)
    m.messages = store.rows("SELECT COUNT(*) c FROM messages")[0]["c"]
    if not sessions:
        return m

    decs = store.decisions()
    by_sess: dict[str, list[dict]] = {}
    for d in decs:
        by_sess.setdefault(d["session_id"], []).append(d)

    handoff_sessions = {sid for sid, ds in by_sess.items() if any(d["handoff"] for d in ds)}
    m.handoff_sessions = len(handoff_sessions)
    m.handoff_rate = m.handoff_sessions / m.sessions

    resolved = 0
    for sid, ds in by_sess.items():
        if sid in handoff_sessions:
            continue
        if any(not d["handoff"] and d["confidence"] >= resolved_conf for d in ds):
            resolved += 1
    m.self_resolved_rate = resolved / m.sessions

    # 首响：每会话第一条用户消息 -> 第一条回复
    frts: list[float] = []
    for sid in sessions:
        rows = store.rows(
            "SELECT sender_type, ts, recv_ts FROM messages WHERE session_id=? ORDER BY recv_ts, rowid",
            (sid,))
        first_u = next((r for r in rows if r["sender_type"] == "user"), None)
        first_r = next((r for r in rows if r["sender_type"] in ("agent", "human")), None)
        if first_u and first_r:
            frts.append(max(0.0, (first_r["ts"] - first_u["recv_ts"]) * 1000))
    m.answered_sessions = len(frts)
    m.unanswered_rate = 1 - len(frts) / m.sessions if m.sessions else 0.0
    m.frt_p50_ms = _pct(frts, 50)
    m.frt_p95_ms = _pct(frts, 95)

    lats = [d["latency_ms"] for d in decs]
    m.agent_latency_p50_ms = _pct(lats, 50)
    m.agent_latency_p95_ms = _pct(lats, 95)
    m.avg_confidence = statistics.mean([d["confidence"] for d in decs]) if decs else 0.0
    m.avg_signal = statistics.mean([d["signal"] for d in decs]) if decs else 0.0

    for d in decs:
        m.intent_dist[d["intent"]] = m.intent_dist.get(d["intent"], 0) + 1
        if d["handoff_reason"]:
            k = d["handoff_reason"].split(":")[0]
            m.handoff_reasons[k] = m.handoff_reasons.get(k, 0) + 1
    return m
