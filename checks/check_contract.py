"""契约自检：证明缺字段能被抓出来。"""
from csagent.contract import Message, Role, MsgType, validate

# (名称, 消息, 期望 ok, 期望 degraded)
cases = [
    ("完整消息", Message(session_id="s1", msg_id="m1", content="多久发货", ts=1700000000.0,
                        sender_type=Role.USER), True, False),
    ("缺 msg_id（CDP 常见）", Message(session_id="s2", msg_id="", content="在吗", ts=1700000000.0,
                                 sender_type=Role.USER), False, False),
    ("缺 sender_type（会抢话）", Message(session_id="s3", msg_id="m3", content="你好",
                                   ts=1700000000.0, sender_type=None), False, False),
    ("缺 msg_type（软降级）", Message(session_id="s4", msg_id="m4", content="有货吗",
                                 ts=1700000000.0, sender_type=Role.USER,
                                 msg_type=MsgType.UNKNOWN), True, True),
    ("Agent 自己发的消息", Message(session_id="s5", msg_id="m5", content="已为您催促",
                                ts=1700000000.0, sender_type=Role.AGENT), True, False),
]
fails = 0
for name, m, expect_ok, expect_deg in cases:
    r = validate(m)
    ok = (r.ok == expect_ok) and (r.degraded == expect_deg)
    fails += 0 if ok else 1
    print(f"[{'PASS' if ok else 'FAIL'}] {name:22s} ok={r.ok} degraded={r.degraded}  {r.summary()}")
print(f"\n{len(cases)-fails}/{len(cases)} passed")
raise SystemExit(1 if fails else 0)
