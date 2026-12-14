"""发送闸门 + 人机协同 自检。

这套自检锁定的是"能不能长期稳定跑而不刷屏、不抢话"的三件事：
1. 默认不自动发送 —— 生成草稿等人工确认；8 道闸每一道都要有中文原因。
2. 会话状态优先 —— 人工接管/转人工锁定的会话一律不发。
3. 审批队列闭环 —— 确认/忽略/改稿的状态迁移正确。

连发聚合的断言在 check_poller_flow.py（那里打的是真实 _one_cycle）。
"""
from __future__ import annotations

import os
import sys
import time

from csagent.poller import Poller
from csagent.sendpolicy import (SendConfig, SendPolicy, is_manual_handoff_request,
                                prepend_ai_intro, sanitize_reply)
from csagent.store import Store

DB = "data/_check_sendpolicy.db"


def fresh(path: str) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    fresh(DB)
    store = Store(DB)

    ok_result = {"reply": "现货商品付款后 48 小时内发出",
                 "intent": "shipment", "confidence": 0.82, "handoff": False}

    # ---------------------------------------------------------- 默认不自动发
    policy = SendPolicy(SendConfig(auto_send=False))
    d = policy.check(ok_result, conv_id="c1", store=store)
    ck("默认走人工确认", d.action == "pending" and "人工确认" in d.reason,
       f"{d.action} {d.reason}")

    policy = SendPolicy(SendConfig(auto_send=True))
    d = policy.check(ok_result, conv_id="c1", store=store)
    ck("开启后可自动发送", d.action == "send", d.reason)

    # ---------------------------------------------------------- 各道闸都有中文原因
    d = policy.check({**ok_result, "confidence": 0.20}, conv_id="c2", store=store)
    ck("低置信度被拦且给原因",
       d.action == "pending" and "置信度" in d.reason, d.reason)

    d = policy.check({**ok_result, "handoff": True, "handoff_reason": "low_signal:0.10"},
                     conv_id="c2", store=store)
    ck("转人工不入发送队列",
       d.action == "pending" and "转人工" in d.reason, d.reason)

    d = policy.check({**ok_result, "guard": {"violations": ["过度承诺:绝对"]}},
                     conv_id="c2", store=store)
    ck("护栏违规被拦", d.action == "pending" and "护栏" in d.reason, d.reason)

    d = policy.check({**ok_result, "intent": "complaint"},
                     conv_id="c2", store=store)
    ck("意图不在白名单被拦",
       d.action == "pending" and "白名单" in d.reason, d.reason)

    d = policy.check({"reply": "", "intent": "shipment", "confidence": 0.9},
                     conv_id="c2", store=store)
    ck("空回复被拦", d.action == "pending" and "为空" in d.reason, d.reason)

    # ---------------------------------------------------------- 会话状态优先
    store.set_handoff("c3", "客户投诉")
    d = policy.check(ok_result, conv_id="c3", store=store)
    ck("转人工锁定的会话不发",
       d.action == "pending" and "人工接待" in d.reason, d.reason)

    store.clear_handoff("c3")
    store.save_conv_state("c4", human_takeover_until=time.time() + 600)
    d = policy.check(ok_result, conv_id="c4", store=store)
    ck("人工临时接管期内不发",
       d.action == "pending" and "人工正在接管" in d.reason, d.reason)

    # ---------------------------------------------------------- 冷却与限流
    store.save_conv_state("c5", last_sent_at=time.time())
    d = policy.check(ok_result, conv_id="c5", store=store)
    ck("会话冷却生效", d.action == "pending" and "冷却" in d.reason, d.reason)

    rate = SendPolicy(SendConfig(auto_send=True, rate_per_min=2))
    rate.record_send()
    rate.record_send()
    d = rate.check(ok_result, conv_id="c6", store=store)
    ck("全局限速生效", d.action == "pending" and "限速" in d.reason, d.reason)

    day = SendPolicy(SendConfig(auto_send=True, daily_limit=0))
    d = day.check(ok_result, conv_id="c7", store=store)
    ck("单日上限生效", d.action == "pending" and "上限" in d.reason, d.reason)

    # ---------------------------------------------------------- 文本处理
    ck("AI 身份声明只加一次",
       prepend_ai_intro("48小时发出", "【AI客服】").count("【AI客服】") == 1)
    ck("已有 AI 字样不重复加",
       "【" not in prepend_ai_intro("我是AI客服，48小时发出", "【AI客服】"))
    ck("清理 Markdown 与内部备注",
       "**" not in sanitize_reply("**加粗**（注：内部备注）内容"))

    # ---------------------------------------------------------- 转人工意图识别
    ck("识别转人工请求", is_manual_handoff_request("我要转人工"))
    ck("识别裸词人工", is_manual_handoff_request("人工"))
    ck("普通消息不误判", not is_manual_handoff_request("多久发货"))

    # ---------------------------------------------------------- 连发聚合
    # 只测 _combine_burst（生产实现）。跨轮缓冲的 Debouncer 已删除：
    # 轮内聚合是权衡后的选择（跨轮等待会损首响），留着不用的类只会误导。
    combined = Poller._combine_burst(["在吗", "[表情]", "多久发货"])
    ck("纯表情不参与拼接", combined == "在吗，多久发货", combined)
    ck("单条保持原样", Poller._combine_burst(["多久发货"]) == "多久发货")
    ck("全部无内容时取末条", Poller._combine_burst(["[表情]", "[图片]"]) == "[图片]")

    # ---------------------------------------------------------- 审批队列闭环
    oid = store.add_outbox("c9", "草稿内容", status="pending", reason="待确认")
    pend = store.outbox(status="pending")
    ck("草稿进入待确认队列", any(r["id"] == oid for r in pend), str(len(pend)))

    store.update_outbox(oid, status="approved", reason="已人工确认")
    ck("确认后状态变更", len(store.outbox(status="approved")) == 1)
    ck("确认不留痕在待办", len(store.outbox(status="pending")) == 0)

    store.update_outbox(oid, status="sent")
    ck("记为已发送", store.count_sent_since(0) == 1)

    # 交回 AI 时清理积压
    store.add_outbox("c9", "另一条草稿", status="pending")
    r = store.clear_handoff("c9", resolve_outbox=True)
    ck("交回AI清理积压草稿", r["resolved_outbox"] >= 1, str(r))

    store.close()
    fresh(DB)

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
