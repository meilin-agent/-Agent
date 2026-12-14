"""真实 msg_id 接入自检。

核心断言：
1. 能从平台响应里提取 (内容 -> msg_id) 映射
2. 有真实 id 时优先使用，不用 DOM 指纹
3. 拿不到时自动回退，不报错
4. 同一消息在两种模式下 id 都稳定
"""
from __future__ import annotations

import sys

from csagent.pdd import ChatSnapshot, PDDWebChat

SNAP = ChatSnapshot(
    url="https://mms.pinduoduo.com/chat-merchant/index.html#/",
    nick="**", conv_id="5336858261018",
    messages=[
        {"idx": 0, "role": "user", "text": "在吗", "time": ""},
        {"idx": 1, "role": "agent", "text": "在的", "time": ""},
        {"idx": 2, "role": "user", "text": "多久发货", "time": ""},
    ],
)

PLATFORM_RESP = {
    "success": True,
    "result": {
        "chatList": [
            {"msgId": "7412", "content": "在吗", "from": 1},
            {"msgId": 7413, "text": "在的", "from": 2},
            {"messageId": "7414", "msgContent": "多久发货", "from": 1},
        ]
    },
}

NESTED_RESP = {
    "data": {"messages": [
        {"clientMsgId": "c-99", "content": "多久发货"},
    ]}
}


def main() -> int:
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    # 1) 提取
    ids = PDDWebChat._extract_msg_ids(PLATFORM_RESP)
    ck("提取出 3 条映射", len(ids) == 3, str(ids))
    ck("msgId 字段", ids.get("在吗") == "7412")
    ck("数字型 msg_id 转字符串", ids.get("在的") == "7413")
    ck("messageId 字段", ids.get("多久发货") == "7414")

    nested = PDDWebChat._extract_msg_ids(NESTED_RESP)
    ck("嵌套结构也能提取", nested.get("多久发货") == "c-99", str(nested))

    # 2) 有真实 id 时优先
    ch = PDDWebChat()
    msgs = ch.to_messages(SNAP, real_ids=ids)
    ck("有真实 id 时使用 pdd- 前缀",
       all(m.msg_id.startswith("pdd-") for m in msgs), str([m.msg_id for m in msgs]))
    ck("真实 id 正确对应",
       msgs[0].msg_id == "pdd-7412" and msgs[2].msg_id == "pdd-7414",
       str([m.msg_id for m in msgs]))

    # 3) 无真实 id 时回退
    fb = ch.to_messages(SNAP, real_ids={})
    ck("无真实 id 时回退 DOM 指纹",
       all(m.msg_id.startswith("dom-") for m in fb), str([m.msg_id for m in fb]))

    # 4) 稳定性
    again = ch.to_messages(SNAP, real_ids=ids)
    ck("真实 id 模式重复调用一致",
       [m.msg_id for m in msgs] == [m.msg_id for m in again])
    again2 = ch.to_messages(SNAP, real_ids={})
    ck("回退模式重复调用一致",
       [m.msg_id for m in fb] == [m.msg_id for m in again2])

    # 5) 部分命中：有 id 的用 id，没有的用指纹
    partial = ch.to_messages(SNAP, real_ids={"在吗": "7412"})
    ck("部分命中时混合使用",
       partial[0].msg_id == "pdd-7412" and partial[2].msg_id.startswith("dom-"),
       str([m.msg_id for m in partial]))

    # 6) 空响应不崩溃
    ck("空响应返回空映射", PDDWebChat._extract_msg_ids({}) == {})
    ck("异常结构不崩溃", PDDWebChat._extract_msg_ids({"a": None}) == {})

    fails = 0
    for n, ok, d in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({d})" if d and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
