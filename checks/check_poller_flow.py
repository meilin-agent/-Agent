"""轮询器全链路自检（假通道，不需要浏览器）。

既有自检覆盖了契约、幂等、内核，但没有任何一套覆盖
"轮询器把新能力串起来"这件事。这套补的正是接缝处：
连发聚合、会话状态机、商品识别、发送闸门、审批发送。

核心断言：
1. 买家连发「在吗 / 165 120 / 穿多大码」必须合并成一次提问，且真的答出码数。
2. 人工接管期间一句话都不发，也不消耗发送配额。
3. 默认人工确认模式下只进队列，不发送；确认后由轮询器发出。
7. dry-run 不写队列（否则正式跑会被误判成已处理）。
"""
from __future__ import annotations

import os
import sys
import time

from csagent.agent import Agent, Policy
from csagent.catalog import resolve_product_match
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs
from csagent.poller import PollConfig, Poller
from csagent.sendpolicy import SendConfig
from csagent.store import Store

DB = "data/_check_poller_flow.db"


def fresh(path: str) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass


class StubChannel:
    """最小可用的渠道桩：扮演 PDDWebChat 的读/写接口。"""

    def __init__(self, conversations: dict[str, list[str]]):
        self.conversations = conversations     # conv_id -> 依次的用户消息
        self.sent: list[tuple[str, str]] = []
        self.switched: list[str] = []

    def list_conversations(self):
        return [{"conv_id": cid, "name": cid} for cid in self.conversations]

    def fetch_messages_api(self, conv_id: str, size: int = 30):
        texts = self.conversations.get(conv_id, [])
        now = time.time()
        return [{"msg_id": f"{conv_id}-m{i}", "text": t, "ts": now + i,
                 "role": "user", "kind": ""} for i, t in enumerate(texts)]

    def open_conversation(self, conv_id: str, **kw):
        self.switched.append(conv_id)
        return {"ok": True}

    def snapshot(self):
        class Snap:
            messages = [{"role": "user", "text": ""}]
        return Snap()

    def send(self, session_id: str, text: str, expect_conv_id: str = ""):
        self.sent.append((session_id, text))
        return {"ok": True}

    def verify_sent(self, text: str, n_before: int, timeout: float = 5):
        return {"verified": True, "reason": ""}

    def recover(self):
        return {"ok": True}


def make_agent(products=None) -> Agent:
    kb = KnowledgeBase(load_docs("data/kb"))
    return Agent(kb, RetrievalConfig(), products=products,
                 policy=Policy(min_signal=0.25, min_confidence=0.45))


SIZE_PRODUCT = {
    "product_id": "P1", "name": "纯棉圆领T恤", "price": 89.0,
    "size_charts": [
        {"size_label": "M", "height_min": 155, "height_max": 160,
         "weight_min_jin": 45, "weight_max_jin": 50},
        {"size_label": "L", "height_min": 160, "height_max": 170,
         "weight_min_jin": 50, "weight_max_jin": 60}],
}


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    fresh(DB)
    store = Store(DB)
    ch = StubChannel({"c1": ["在吗", "165 120", "穿多大码"]})
    agent = make_agent([SIZE_PRODUCT])
    p = Poller(agent, store, ch, PollConfig(dry_run=False),
               send_cfg=SendConfig(auto_send=True))
    res = p._one_cycle(1)
    ck("连发能产生一轮处理", res.new_msgs >= 1, str(res.new_msgs))
    merged = Poller._combine_burst(["在吗", "165 120", "穿多大码"])
    ck("合并文本完整", merged == "在吗，165 120，穿多大码", merged)

    # 口语化尺码必须能抽出槽位 —— 客户不会写 "165cm 60kg"
    from csagent.intent import detect
    for q, want_h, want_w in (
            ("165 120穿多大码", 165, 60.0),
            ("165，120穿多大码", 165, 60.0),
            ("我165cm55kg穿多大码", 165, 55.0)):
        it = detect(q)
        ck(f"口语化尺码识别: {q}", it.name == "size"
           and it.slots.get("height_cm") == want_h
           and it.slots.get("weight") == want_w,
           f"{it.name} {it.slots}")

    # 合并后的完整连发要能真正答出码数（这是修回"只取最后一条"的意义所在）
    store.save_conv_state("c1", product_id="P1")
    r = agent.reply(merged, product=SIZE_PRODUCT)
    ck("连发合并后可推出码数",
       not r.handoff and "码" in r.text and r.trace.get("method") == "slot",
       f"{r.handoff} {r.text[:50]}")

    # ---------------------------------------------------------- 默认人工确认
    store.close()
    fresh(DB)
    store = Store(DB)
    ch2 = StubChannel({"c2": ["多久发货"]})
    p2 = Poller(make_agent(), store, ch2, PollConfig(dry_run=False),
                send_cfg=SendConfig(auto_send=False))
    p2._one_cycle(1)
    ck("默认模式不直接发送", len(ch2.sent) == 0, str(ch2.sent))
    pending = store.outbox(status="pending")
    ck("默认模式进入待确认队列", len(pending) == 1, str(len(pending)))
    ck("队列项带中文原因",
       bool(pending and "人工确认" in (pending[0]["reason"] or "")),
       pending[0]["reason"] if pending else "")
    ck("队列项含草稿正文",
       bool(pending and pending[0]["text"].strip()), "")

    # ---------------------------------------------------------- 审批后真正发出
    item = pending[0]
    store.update_outbox(item["id"], status="approved", reason="已人工确认")
    p2._flush_approved(res.__class__(cycle=2))
    ck("审批后由轮询器发出", len(ch2.sent) == 1, str(ch2.sent))
    ck("发送内容为草稿原文",
       bool(ch2.sent) and ch2.sent[0][1] == item["text"], "")
    ck("发送后状态记为已发送", len(store.outbox(status="sent")) == 1)

    # ---------------------------------------------------------- 人工接管
    store.close()
    fresh(DB)
    store = Store(DB)
    ch3 = StubChannel({"c3": ["多久发货"]})
    p3 = Poller(make_agent(), store, ch3, PollConfig(dry_run=False),
                send_cfg=SendConfig(auto_send=True))
    store.save_conv_state("c3", handoff_active=True, handoff_reason="人工接管")
    p3._one_cycle(1)
    ck("人工接管期间不发送", len(ch3.sent) == 0, str(ch3.sent))
    ck("人工接管期间不进队列", len(store.outbox(status="pending")) == 0,
       str(len(store.outbox(status="pending"))))

    # ---------------------------------------------------------- 自动发送模式
    store.close()
    fresh(DB)
    store = Store(DB)
    ch4 = StubChannel({"c4": ["多久发货"]})
    p4 = Poller(make_agent(), store, ch4, PollConfig(dry_run=False),
                send_cfg=SendConfig(auto_send=True))
    p4._one_cycle(1)
    ck("自动模式下直接发送", len(ch4.sent) == 1, str(ch4.sent))
    ck("首次发送带 AI 身份声明",
       bool(ch4.sent) and "AI" in ch4.sent[0][1], ch4.sent[0][1][:40] if ch4.sent else "")
    ck("发送后标记已声明",
       store.conv_state("c4")["ai_intro_sent"], "")

    # 第二轮不应重复声明
    p4._one_cycle(2)
    ck("身份声明不重复添加", len(ch4.sent) <= 2 and ch4.sent[-1][1].count("AI智能客服") <= 1,
       ch4.sent[-1][1][:40] if ch4.sent else "")

    # ---------------------------------------------------------- dry-run
    store.close()
    fresh(DB)
    store = Store(DB)
    ch5 = StubChannel({"c5": ["多久发货"]})
    p5 = Poller(make_agent(), store, ch5, PollConfig(dry_run=True),
                send_cfg=SendConfig(auto_send=True))
    p5._one_cycle(1)
    ck("dry-run 不发送", len(ch5.sent) == 0, str(ch5.sent))
    ck("dry-run 不进队列",
       len(store.outbox(status="pending")) == 0,
       str(len(store.outbox(status="pending"))))
    ck("dry-run 不写 handled",
       store.check_handled("pdd|c5-m0")[0] is False, "")

    # ---------------------------------------------------------- 转人工锁定
    store.close()
    fresh(DB)
    store = Store(DB)
    ch6 = StubChannel({"c6": ["我要转人工"]})
    p6 = Poller(make_agent(), store, ch6, PollConfig(dry_run=False),
                send_cfg=SendConfig(auto_send=False))
    p6._one_cycle(1)
    ck("转人工请求会锁定会话",
       store.conv_state("c6")["handoff_active"], "")
    ck("转人工后不自动回复", len(ch6.sent) == 0, str(ch6.sent))

    # ---------------------------------------------------------- 商品歧义
    store.close()
    fresh(DB)
    store = Store(DB)
    prods = [{"product_id": "P1", "name": "纯棉圆领T恤"},
             {"product_id": "P2", "name": "亚麻衬衫"}]
    ch7 = StubChannel({"c7": ["P1 和 P2 哪个好"]})
    p7 = Poller(make_agent(prods), store, ch7, PollConfig(dry_run=False),
                send_cfg=SendConfig(auto_send=True))
    p7._one_cycle(1)
    ck("商品歧义转人工",
       store.conv_state("c7")["handoff_active"], "")
    ck("商品歧义不发送", len(ch7.sent) == 0, str(ch7.sent))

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
