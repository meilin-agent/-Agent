"""验证四件事：幂等、去重边界、人工接管、契约门禁。

剧本（对应之前给出的时间线表）：
  t0  用户「多久发货」            -> 回复
  t1  重推 t0（msg_id 相同）      -> 不回复
  t2  用户「在吗」                -> 回复
  t3  用户「在吗」（不同 msg_id）  -> 必须再回复（关键！）
  t4  人工「我是售后专员」         -> 接管，不回复
  t5  用户「那什么时候能退」       -> 不回复（已接管）
  t6  缺 msg_id 的消息            -> 拒收
"""
from __future__ import annotations

import os
import sys

from csagent.channels.fake import FakeChannel, Script
from csagent.contract import MsgType, Role
from csagent.service import ConversationService
from csagent.store import Store


class StubResponder:
    """桩内核：只为验证编排逻辑，不做真正的 RAG。"""
    def reply(self, msg, history):
        n = len([h for h in history if h.sender_type is Role.USER])
        return f"[第{n+1}轮] 收到：{msg.content}"


def run(store_path: str = "data/check_behaviour.db"):
    if os.path.exists(store_path):
        os.remove(store_path)
    store = Store(store_path)
    ch = FakeChannel(clock_offset_s=0.0)
    svc = ConversationService(store, StubResponder(), ch.send)
    script = Script()
    script._ch = ch

    results: list[tuple[str, object]] = []

    # t0
    e0 = script.add(0, "多久发货", expect_reply=True, note="正常提问")
    r0 = svc.handle(e0.message)
    results.append(("t0 正常提问应回复", r0.replied is True))
    results.append(("t0 应发出 1 条", ch.count() == 1))

    # t1 重推同一条
    r1 = svc.handle(e0.message)
    results.append(("t1 重推应判重复", r1.duplicate is True))
    results.append(("t1 重推不应回复", r1.replied is False))
    results.append(("t1 总发送仍为 1 条", ch.count() == 1))

    # t2 用户「在吗」
    e2 = script.add(10, "在吗", expect_reply=True, note="第一遍在吗")
    r2 = svc.handle(e2.message)
    results.append(("t2 应回复", r2.replied is True))

    # t3 同文本、不同 msg_id —— 必须再回
    e3 = script.add(20, "在吗", expect_reply=True, note="第二遍在吗")
    r3 = svc.handle(e3.message)
    results.append(("t3 同文本不同id应再回复", r3.replied is True))
    results.append(("t3 不能被当成重复", r3.duplicate is False))
    results.append(("t3 总发送应为 3 条", ch.count() == 3))

    # t4 人工接管
    e4 = script.add(30, "我是售后专员，我来处理", sender=Role.HUMAN,
                    user_id="agent_007", expect_reply=False, note="人工介入")
    r4 = svc.handle(e4.message)
    results.append(("t4 应触发接管", r4.took_over is True))
    results.append(("t4 接管本身不回复", r4.replied is False))

    # t5 接管后用户再问
    e5 = script.add(40, "那什么时候能退", expect_reply=False, note="接管后追问")
    r5 = svc.handle(e5.message)
    results.append(("t5 接管后不回复", r5.replied is False))
    results.append(("t5 原因应为已接管", "taken_over" in (r5.skipped_reason or "")))
    results.append(("t5 总发送仍为 3 条", ch.count() == 3))

    # t6 缺 msg_id
    bad = ch.make("你好", msg_id="")
    r6 = svc.handle(bad)
    results.append(("t6 缺msg_id应拒收", r6.accepted is False))
    results.append(("t6 应指出msg_id缺失", "msg_id" in (r6.skipped_reason or "")))

    # 额外：不同会话之间互不影响
    e7 = script.add(50, "多久发货", session_id="s2", expect_reply=True, note="另一个会话")
    r7 = svc.handle(e7.message)
    results.append(("其他会话不受接管影响", r7.replied is True))

    store.close()
    return results, ch


def main():
    results, ch = run()
    fails = 0
    for name, ok in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    print("\n实际发送记录：")
    for s in ch.sent:
        print(f"  #{s['seq']} [{s['session_id']}] {s['text']}")
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()
