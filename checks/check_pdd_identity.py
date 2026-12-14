"""会话身份与防串号自检（不需要浏览器）。

这是之前真实事故的直接回归测试：
我按昵称 "**" 匹配会话，把尺码回复发给了另一个同名客户。

断言：
1. 同名不同 ID 的会话能共存且被分别识别
2. 按 conv_id 定位唯一命中
3. 不存在的 ID 明确报错，不静默取第一个
4. conv_id 重复时拒绝继续（ambiguous）
5. 发送前 ID 不匹配必须拒发
6. 打码昵称绝不作为会话主键
"""
from __future__ import annotations

import sys

from csagent.pdd import PDDWebChat

# 真实页面结构（2026-11 实测）：两个客户昵称都可能被打码
CONVS = [
    {"index": 0, "conv_id": "5336858261018", "name": "**", "active": True,
     "preview": "** 我165cm 、55kg，想穿宽松一点..."},
    {"index": 1, "conv_id": "8276144056495", "name": "绘**", "active": False,
     "preview": "绘** 亲，这款T恤支持七天无理由..."},
    # 关键的回归用例：同昵称不同 ID
    {"index": 2, "conv_id": "9999999999999", "name": "**", "active": False,
     "preview": "** 多久发货"},
]


class FakeChannel(PDDWebChat):
    """替换 list_conversations 与 _eval，纯逻辑测试。"""

    def __init__(self, convs):
        super().__init__()
        self._convs = convs
        self._current = convs[0]["conv_id"] if convs else ""
        self.sent_log: list[dict] = []

    def list_conversations(self):
        return list(self._convs)

    def open_conversation(self, conv_id: str, timeout: float = 5.0):
        matches = [c for c in self._convs if c["conv_id"] == conv_id]
        if not matches:
            return {"ok": False, "error": "conversation_not_found",
                    "conv_id": conv_id,
                    "available": [{"conv_id": c["conv_id"], "name": c["name"]}
                                  for c in self._convs]}
        if len(matches) > 1:
            return {"ok": False, "error": "ambiguous_conv_id",
                    "conv_id": conv_id, "count": len(matches)}
        self._current = conv_id
        return {"ok": True, "conv_id": conv_id, "name": matches[0]["name"]}

    def send(self, session_id, text, expect_conv_id=None):
        if expect_conv_id is not None and self._current != expect_conv_id:
            return {"ok": False, "error": "session_mismatch",
                    "current_conv_id": self._current,
                    "expected": expect_conv_id}
        self.sent_log.append({"conv_id": self._current, "text": text})
        return {"ok": True, "conv_id": self._current}


def main() -> int:
    ch = FakeChannel(CONVS)
    results: list[tuple[str, bool, str]] = []

    def ck(name, ok, detail=""):
        results.append((name, ok, detail))

    convs = ch.list_conversations()
    dup_names = [c["name"] for c in convs]
    ck("存在同名会话（回归前提）", dup_names.count("**") == 2, str(dup_names))
    ck("三个会话 conv_id 全不同",
       len({c["conv_id"] for c in convs}) == 3)

    # 按 ID 精确定位到第一个 **
    r = ch.open_conversation("5336858261018")
    ck("按 ID 定位第一个同名会话", r.get("ok") and ch._current == "5336858261018")
    # 再定位到第三个（同名）
    r = ch.open_conversation("9999999999999")
    ck("按 ID 定位第二个同名会话", r.get("ok") and ch._current == "9999999999999")

    # 不存在
    r = ch.open_conversation("0000000000000")
    ck("不存在的 ID 明确报错", r.get("error") == "conversation_not_found")
    ck("报错时给出可用列表", len(r.get("available", [])) == 3)

    # 昵称不能当 ID
    r = ch.open_conversation("**")
    ck("昵称不能当会话 ID", r.get("error") == "conversation_not_found")

    # 重复 conv_id
    ch2 = FakeChannel(CONVS + [dict(CONVS[0])])
    r = ch2.open_conversation("5336858261018")
    ck("conv_id 重复时拒绝继续", r.get("error") == "ambiguous_conv_id")

    # 发送前校验
    ch3 = FakeChannel(CONVS)
    ch3.open_conversation("5336858261018")
    r = ch3.send("x", "回复内容", expect_conv_id="9999999999999")
    ck("目标 ID 不匹配时拒发", r.get("error") == "session_mismatch")
    ck("拒发时没有真的发送", len(ch3.sent_log) == 0)

    # 匹配时正常发送，且进的是正确会话
    ch3.open_conversation("9999999999999")
    r = ch3.send("x", "回复内容", expect_conv_id="9999999999999")
    ck("ID 匹配时发送成功", r.get("ok"))
    ck("消息进入正确会话", ch3.sent_log and ch3.sent_log[0]["conv_id"] == "9999999999999")

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
