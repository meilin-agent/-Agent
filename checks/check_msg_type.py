"""消息类型分流自检。

背景（真实踩坑）：
1. 平台把系统提示（催促/超时）的 from.role 标成 user，type=31。
   不按 type 过滤就会把它当成客户提问，触发无意义回复。
2. 商品卡 type=64 的 content 只有 "[咨询商品规格]"，
   真正的商品名/价格在 info.data 里，不提取就完全丢失。

本套件锁定这两条行为，防止回归。
"""
from __future__ import annotations

import sys

sys.path.insert(0, ".")

from csagent.poller import Poller

PASS = 0
FAIL = 0


def ck(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name}  {detail}")


def m(role: str, kind: str, text: str, ts: float, mid: str = "", payload=None) -> dict:
    return {"role": role, "kind": kind, "text": text, "msg_id": mid or str(ts),
            "ts": ts, "payload": payload or {}}


def main() -> int:
    # 1) 系统提示不能触发回复
    msgs = [
        m("agent", "text", "现货48小时内发出", 1),
        m("user", "text", "体重区间呢", 2),
        m("system", "system", "消费者催促您，请尽快回复！", 3),
    ]
    pend = Poller._pending_from_api(msgs)
    ck("系统提示(type=31)不计入待回复",
       [p["text"] for p in pend] == ["体重区间呢"], str(pend))

    # 2) 只有系统提示、客服已回复 -> 无待回复
    msgs2 = [
        m("user", "text", "在吗", 1),
        m("agent", "text", "在的，请问有什么可以帮您～", 2),
        m("system", "system", "消费者催促您", 3),
    ]
    ck("客服已回复后系统催促不触发二次回复",
       Poller._pending_from_api(msgs2) == [])

    # 3) 商品卡算待回复，且带商品名
    msgs3 = [
        m("agent", "text", "您好", 1),
        m("user", "goods_card", "260g重磅纯棉短袖T恤", 2, payload={
            "goods_id": "103635383", "goods_name": "260g重磅纯棉短袖T恤",
            "goods_price": 8900}),
    ]
    pend3 = Poller._pending_from_api(msgs3)
    ck("商品卡(type=64)计为待回复",
       len(pend3) == 1 and pend3[0]["kind"] == "goods_card", str(pend3))
    ck("商品卡保留商品名",
       pend3 and "T恤" in pend3[0]["text"], str(pend3[0]["text"] if pend3 else ""))
    ck("商品卡保留结构化 payload",
       pend3 and pend3[0]["payload"].get("goods_id") == "103635383")

    # 4) 连续多条客户消息都要收集
    msgs4 = [
        m("agent", "text", "您好", 1),
        m("user", "text", "你卖什么品", 2),
        m("user", "text", "多久发货", 3),
    ]
    pend4 = Poller._pending_from_api(msgs4)
    ck("连续多条客户消息全部收集",
       [p["text"] for p in pend4] == ["你卖什么品", "多久发货"], str(pend4))

    # 5) agent 消息之后不应继续往前收集
    msgs5 = [
        m("user", "text", "旧问题", 1),
        m("agent", "text", "已回答", 2),
        m("user", "text", "新问题", 3),
    ]
    pend5 = Poller._pending_from_api(msgs5)
    ck("遇到客服回复即停止回溯",
       [p["text"] for p in pend5] == ["新问题"], str(pend5))

    print(f"\n{PASS}/{PASS + FAIL} passed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
