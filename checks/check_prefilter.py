"""会话初筛 + 待回复判定 自检。

重要教训（2026-12）：
曾经用"列表预览"判断是否切入会话来优化性能，结果平台把预览替换成了
系统提示（"您好像还没有配置常见问题回答..."），导致真实待回复消息被漏掉。
所以现在的策略是：**永远返回 True，必须进会话读真实消息**。

本测试只断言**生产路径上真正被使用的东西**：
1. `_worth_opening` 永远返回 True（不再用 preview 做门禁）
2. `_pending_from_api` 从接口消息里正确取出待回复
3. `_combine_burst` 把连发合并成一次提问
4. `is_non_content` 的无内容判定

刻意不测的：`_pending_hint` 与 `pending_user_messages`。
它们已不在实时链路上（轮询器走 `_pending_from_api` + `_combine_burst`），
测它们只会给人的安全感——真正保护行为的是 check_poller_flow.py。
"""
from __future__ import annotations

import sys

from csagent.poller import Poller, is_non_content


def conv(preview: str, active: bool = False, cid: str = "x",
         last_from_cs: bool = False) -> dict:
    return {"conv_id": cid, "name": "n", "active": active,
            "preview": preview, "last_from_cs": last_from_cs}


def msg(role: str, text: str, kind: str = "") -> dict:
    return {"role": role, "text": text, "kind": kind, "msg_id": f"m-{text}"}


def main() -> int:
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    # ---------------------------------------------------------- 初筛：永远切入
    cases = [
        ("催促提示", "** 消费者催促您，请尽快回复！ 14:59 已等待3分钟"),
        ("已等待提示", "** 多久发货 14:55 已等待2分钟"),
        ("超时提示", "** 在吗 14:55 158秒后超时"),
        ("客户发表情", "绘** [动画表情] 16:21"),
        # 回归：预览被系统提示覆盖时，仍然必须切入
        ("预览是系统提示", "** 您好像还没有配置消费者问到的常见问题回答，建议您尽快完善"),
        ("客服长回复", "** 现货商品付款后48小时内发出，节假日顺延 16:37"),
        ("空预览", ""),
    ]
    for name, preview in cases:
        got = Poller._worth_opening(conv(preview))
        ck(f"{name} -> 必须切入", got is True, f"got={got}")

    # ---------------------------------------------------------- 待回复判定（生产实现）
    msgs = [msg("user", "在吗"), msg("agent", "在的"), msg("user", "多久发货")]
    pend = Poller._pending_from_api(msgs)
    ck("只取客服回复之后的消息",
       [m["text"] for m in pend] == ["多久发货"], str([m["text"] for m in pend]))

    msgs2 = [msg("user", "多久发货"), msg("agent", "48小时内")]
    ck("客服已回复则无待回复",
       Poller._pending_from_api(msgs2) == [], "")

    # 系统提示必须排除，否则会当成客户提问
    msgs3 = [msg("user", "在吗"), msg("system", "消费者催促您尽快回复"),
             msg("user", "多久发货", kind="system")]
    pend3 = Poller._pending_from_api(msgs3)
    ck("系统消息被排除",
       [m["text"] for m in pend3] == ["在吗"], str([m["text"] for m in pend3]))

    # ---------------------------------------------------------- 连发合并
    ck("连发合并为一次提问",
       Poller._combine_burst(["在吗", "165 120", "穿多大码"]) == "在吗，165 120，穿多大码",
       Poller._combine_burst(["在吗", "165 120", "穿多大码"]))
    ck("纯表情不参与拼接",
       Poller._combine_burst(["在吗", "[表情]", "多久发货"]) == "在吗，多久发货")
    ck("单条保持原样", Poller._combine_burst(["多久发货"]) == "多久发货")

    # ---------------------------------------------------------- 无内容判定
    ck("表情判为无内容", is_non_content("[表情]"))
    ck("纯标点判为无内容", is_non_content("。。。"))
    ck("emoji 判为无内容", is_non_content("😀"))
    ck("正常文字不是无内容", not is_non_content("在吗"))
    ck("英文不是无内容", not is_non_content("hello"))

    fails = 0
    for n, ok, d in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({d})" if d and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
