"""Agent 端到端自检：答对、拒答、转人工三类行为都要验证。"""
from __future__ import annotations

import sys

from csagent.agent import Agent
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs

# (问题, 期望转人工, 期望答案里必须包含的关键词)
CASES = [
    ("多久发货", False, "48"),
    ("怎么还没发货", False, "订单"),
    ("快递到哪了", False, "物流"),
    ("包邮吗", False, "99"),
    ("我165 50kg穿哪个码", False, "M"),
    ("支持七天无理由吗", False, "7 天"),
    ("退款多久到账", False, "工作日"),
    ("满300减50和店铺券能叠加吗", False, "叠加"),
    ("面料是什么材质", False, "棉"),
    ("是正品吗", False, "正品"),
    # 模糊购物意图：引导，不转人工（回归：这里曾误转人工）
    ("买东西", False, "请问您想了解"),
    ("我想买衣服", False, "请问您想了解"),
    ("看看", False, "请问您想了解"),
    ("这个多少钱", False, "请问您想了解"),
    # 完全无关：转人工
    ("你们老板是谁", True, None),
    ("今天天气怎么样", True, None),
    ("转人工", True, None),
    ("我要投诉，你们这是欺诈", True, None),
    ("帮我看看这个和那个哪个好", False, "请问您想了解"),
]


def main() -> int:
    agent = Agent(KnowledgeBase(load_docs("data/kb")), RetrievalConfig())
    fails = 0
    for q, expect_handoff, must_contain in CASES:
        r = agent.reply(q)
        ok = r.handoff == expect_handoff
        detail = ""
        if ok and not expect_handoff and must_contain:
            if must_contain not in r.text:
                ok = False
                detail = f" 答案缺少关键词 '{must_contain}'"
        if ok and expect_handoff:
            detail = f" reason={r.handoff_reason}"
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {q:22s} handoff={r.handoff}{detail}")
    print(f"\n{len(CASES)-fails}/{len(CASES)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
