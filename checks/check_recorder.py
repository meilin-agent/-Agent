"""用合成的 CDP 事件验证采集与分析逻辑（不需要真浏览器）。

真实 CDP 事件长这样：
  Network.webSocketFrameReceived {requestId, timestamp, response:{payloadData}}
这里按同样结构喂进去，验证：
  1. 帧被正确归到对应 WebSocket
  2. 进出方向区分正确
  3. 疑似消息帧的识别规则能把"聊天消息"和"心跳包"分开
"""
from __future__ import annotations

import json
import sys

from csagent.cdp.client import NetworkRecorder
from probe.pdd_probe import analyze, looks_like_message

CHAT_FRAME = json.dumps({
    "type": "message",
    "msg_id": "7412",
    "session_id": "sess_88",
    "from_uid": "u_1024",
    "from_nick": "买家小王",
    "content": "在吗，这个多久发货",
    "send_time": 1700000000123,
    "msg_type": 1,
}, ensure_ascii=False)

HEARTBEAT = '{"type":"ping"}'
ACK = json.dumps({"ack": 7412})


def build_recorder() -> NetworkRecorder:
    rec = NetworkRecorder()
    rec.handle("Network.webSocketCreated",
               {"requestId": "ws1", "url": "wss://mms.pinduoduo.com/chat/ws"})
    rec.handle("Network.webSocketFrameReceived",
               {"requestId": "ws1", "timestamp": 1.0,
                "response": {"payloadData": CHAT_FRAME}})
    rec.handle("Network.webSocketFrameSent",
               {"requestId": "ws1", "timestamp": 1.1,
                "request": {"payloadData": ACK}})
    rec.handle("Network.webSocketFrameReceived",
               {"requestId": "ws1", "timestamp": 1.2,
                "response": {"payloadData": HEARTBEAT}})
    rec.handle("Network.requestWillBeSent",
               {"requestId": "r1", "type": "XHR",
                "request": {"url": "https://mms.pinduoduo.com/api/chat/session_list",
                            "method": "POST"}})
    rec.handle("Network.responseReceived",
               {"requestId": "r1", "response": {"status": 200, "mimeType": "application/json"}})
    return rec


def main() -> int:
    rec = build_recorder()
    snap = rec.snapshot()
    results = []

    results.append(("WS 连接被记录", len(snap["websockets"]) == 1))
    ws = snap["websockets"]["ws1"]
    results.append(("帧数 = 3", len(ws["frames"]) == 3))
    results.append(("方向区分正确",
                    [f["dir"] for f in ws["frames"]] == ["in", "out", "in"]))
    results.append(("URL 保留", "chat/ws" in ws["url"]))

    results.append(("聊天帧被识别", looks_like_message(CHAT_FRAME) is True))
    results.append(("心跳帧不被误判", looks_like_message(HEARTBEAT) is False))
    results.append(("短 ack 不被误判", looks_like_message(ACK) is False))

    rep = analyze(rec, duration=1.0)
    results.append(("分析出 1 条疑似消息", len(rep["candidates"]) == 1))
    if rep["candidates"]:
        keys = rep["candidates"][0]["keys"]
        results.append(("解析出 msg_id 字段", "msg_id" in keys))
        results.append(("解析出 session_id 字段", "session_id" in keys))
        results.append(("解析出 from_uid 字段", "from_uid" in keys))
    results.append(("识别出聊天类 HTTP 接口", len(rep["msg_apis"]) >= 1))

    fails = 0
    for n, ok in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
