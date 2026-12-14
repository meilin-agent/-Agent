"""WebChatAdapter 自检：字段映射、角色判定、容错。

关键验证点：
- 扁平帧和嵌套帧都能解析
- 心跳/ack 被丢弃
- 未知发送者被丢弃（不猜）
- 缺 msg_id 的帧被拒收
- 毫秒/秒时间戳都能正确归一化
- 统计能反映每一类丢弃原因
"""
from __future__ import annotations

import json
import sys

from csagent.channels.webchat import (FieldSpec, MessageMapping,
                                      WebChatAdapter, find_key)
from csagent.contract import MsgType, Role

MAP = MessageMapping(
    msg_id=FieldSpec(["msgId"], keys=["msgId", "messageId", "id"]),
    session_id=FieldSpec(["sessionId"], keys=["sessionId", "cid", "conversationId"]),
    content=FieldSpec(["content"], keys=["content", "text", "body"]),
    ts=FieldSpec(["ts"], keys=["ts", "sendTime", "timestamp", "createTime"]),
    sender_type=FieldSpec(["from"], keys=["from", "senderType", "sender", "role"]),
    msg_type=FieldSpec(["msgType"], keys=["msgType", "type"]),
)

FLAT_USER = json.dumps({"msgId": "7412", "sessionId": "s88", "from": 1,
                        "content": "在吗", "ts": 1700000000123, "msgType": 1},
                       ensure_ascii=False)
FLAT_AGENT = json.dumps({"msgId": "7413", "sessionId": "s88", "from": 2,
                         "content": "在的", "ts": 1700000002}, ensure_ascii=False)
FLAT_HUMAN = json.dumps({"msgId": "7414", "sessionId": "s88", "from": 3,
                         "content": "我是售后", "ts": 1700000002}, ensure_ascii=False)
NESTED = json.dumps({"data": {"message": {"id": 7415, "cid": "c9",
                                         "senderType": "buyer",
                                         "body": {"text": "多久发货"},
                                         "sendTime": 1700000004000}}},
                    ensure_ascii=False)
HEARTBEAT = '{"type":"ping"}'
ACK = '{"ack":7412}'
UNKNOWN_SENDER = json.dumps({"msgId": "9", "sessionId": "s", "from": 99,
                             "content": "x", "ts": 1700000000})
NO_MSGID = json.dumps({"sessionId": "s", "from": 1, "content": "缺id",
                       "ts": 1700000000}, ensure_ascii=False)


def main() -> int:
    a = WebChatAdapter(MAP)
    results = []

    m = a.parse(FLAT_USER)
    results.append(("扁平帧解析为用户", m is not None and m.sender_type is Role.USER))
    results.append(("内容正确", m is not None and m.content == "在吗"))
    results.append(("毫秒时间戳归一化", m is not None and abs(m.ts - 1700000000.123) < 0.01))
    results.append(("msg_id 正确", m is not None and m.msg_id == "7412"))

    m2 = a.parse(FLAT_AGENT)
    results.append(("agent 角色识别", m2 is not None and m2.sender_type is Role.AGENT))
    results.append(("秒时间戳不重复除", m2 is not None and abs(m2.ts - 1700000002) < 0.01))

    m3 = a.parse(FLAT_HUMAN)
    results.append(("human 角色识别（接管依赖它）",
                    m3 is not None and m3.sender_type is Role.HUMAN))

    m4 = a.parse(NESTED)
    results.append(("嵌套帧能解析", m4 is not None))
    results.append(("嵌套帧内容为纯文本",
                    m4 is not None and m4.content == "多久发货"))

    results.append(("心跳被丢弃", a.parse(HEARTBEAT) is None))
    results.append(("ack 被丢弃", a.parse(ACK) is None))
    results.append(("未知发送者被丢弃（不猜）", a.parse(UNKNOWN_SENDER) is None))
    results.append(("缺 msg_id 被拒收", a.parse(NO_MSGID) is None))

    s = a.stats
    results.append(("统计：输入 8 帧", s["frames"] == 8))
    results.append(("统计：解析成功 4 条", s["parsed"] == 4))
    results.append(("统计：无角色 3 条", s["no_role"] == 3))
    results.append(("统计：缺字段 1 条", s["invalid"] == 1))

    # 强制指定单位时，按配置来
    from csagent.channels.webchat import _to_ts
    results.append(("强制 ms 单位生效", abs(_to_ts(1700000000123, "ms") - 1700000000.123) < 0.01))
    results.append(("强制 s 单位生效", _to_ts(1700000000, "s") == 1700000000))
    results.append(("auto 识别 13 位为毫秒",
                    abs(_to_ts(1700000000123, "auto") - 1700000000.123) < 0.01))
    results.append(("auto 识别 10 位为秒", _to_ts(1700000000, "auto") == 1700000000))

    # find_key 只返回标量
    results.append(("find_key 不返回容器",
                    find_key({"a": {"body": {"text": "hi"}}}, {"body"}) is None))
    results.append(("find_key 能取到深层标量",
                    find_key({"a": {"body": {"text": "hi"}}}, {"text"}) == "hi"))

    fails = 0
    for name, ok in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    print(f"统计明细: {s}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
