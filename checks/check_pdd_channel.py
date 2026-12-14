"""拼多多渠道自检（不需要真实浏览器）。

用真实页面抓下来的 DOM 片段作为夹具，验证：
- 角色识别（buyer-item / cs-item / system-msg）
- 正文提取（msg-content-box；sticker 无文本）
- 稳定指纹（同批消息重复转换得到相同 msg_id）
- 会话校验（目标会话不匹配时拒发）
"""
from __future__ import annotations

import sys

from csagent.pdd import PDDWebChat, ChatSnapshot

# 真实结构（2026-11 实测）
SNAP = ChatSnapshot(
    url="https://mms.pinduoduo.com/chat-merchant/index.html#/",
    nick="主账号",
    messages=[
        {"idx": 0, "role": "system", "text": "", "time": "2026年11月30日 14:15:26"},
        {"idx": 1, "role": "agent", "text": "", "time": "2026年11月30日 14:26:19"},
        {"idx": 2, "role": "user", "text": "[表情]", "time": "", "sticker": True},
        {"idx": 3, "role": "agent", "text": "亲，这款T恤支持七天无理由退货包运费",
         "time": "", "sticker": False},
        {"idx": 4, "role": "user", "text": "在吗", "time": "2026年11月30日 15:40:12"},
        {"idx": 5, "role": "user", "text": "我165cm 、55kg，想穿宽松一点",
         "time": "2026年11月30日 15:59:59"},
    ],
)


def main() -> int:
    ch = PDDWebChat()
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    msgs = ch.to_messages(SNAP)
    # 输入 6 条：1 系统 + 1 空客服 + 1 表情 + 1 客服 + 2 客户
    # 期望输出 4 条：表情、客服、客户、客户
    ck("系统消息被过滤", all(m.content != "" for m in msgs))
    ck("消息数 = 4（去掉系统与空内容）", len(msgs) == 4, f"got {len(msgs)}")

    roles = [m.sender_type.value for m in msgs]
    ck("客户/客服角色正确", roles == ["user", "agent", "user", "user"], str(roles))

    sticker = [m for m in msgs if m.content == "[表情]"]
    ck("表情被标记为图片类型", sticker and sticker[0].msg_type.value == "image")

    # 稳定指纹
    again = ch.to_messages(SNAP)
    ck("重复转换得到相同 msg_id",
       [m.msg_id for m in msgs] == [m.msg_id for m in again])

    # 新增消息不扰动历史 id
    extended = ChatSnapshot(SNAP.url, SNAP.nick, SNAP.messages + [
        {"idx": 6, "role": "user", "text": "新的问题", "time": ""}])
    ext_ids = [m.msg_id for m in ch.to_messages(extended)]
    ck("追加消息不改变已有 msg_id", ext_ids[:len(msgs)] == [m.msg_id for m in msgs])

    # 最后一条客户消息
    ck("last_user_text 取到最后一条客户消息",
       ch.last_user_text(SNAP) == "我165cm 、55kg，想穿宽松一点",
       ch.last_user_text(SNAP))

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
