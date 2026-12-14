"""槽位适配自检：尺码表解析、边界推理、护栏协同。

核心断言：答案里的数字必须来自"客户自己说的"或"尺码表原文"，
不能出现凭空多出来的数字。
"""
from __future__ import annotations

import re
import sys

from csagent.agent import Agent
from csagent.guard import _numbers
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs
from csagent.slots import advise_size, detect_preference, parse_size_table

SIZE_BODY = """
Q: 165cm 50kg 穿哪个码？
A: 参考尺码表：S 码适合 155-160cm / 45-50kg；M 码适合 160-165cm / 50-55kg；
L 码适合 165-170cm / 55-60kg。
"""


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    rows = parse_size_table(SIZE_BODY)
    ck("尺码表解析出 3 行", len(rows) == 3, f"got {len(rows)}")
    ck("S 码区间正确",
       rows and rows[0].code == "S" and rows[0].height_min == 155
       and rows[0].weight_max == 50)

    # 区间命中
    a = advise_size({"height_cm": 158, "weight": 47}, SIZE_BODY, False)
    ck("158/47 命中 S", a.handled and "S 码" in a.text, a.text[:50])
    # 宽松偏好升一码
    a = advise_size({"height_cm": 165, "weight": 55}, SIZE_BODY, True)
    ck("165/55 宽松选 L", a.handled and "L 码" in a.text, a.text[:50])
    # 修身偏好不升码
    a = advise_size({"height_cm": 165, "weight": 55}, SIZE_BODY, False)
    ck("165/55 默认选 M", a.handled and "M 码" in a.text, a.text[:50])
    # 超上限
    a = advise_size({"height_cm": 160, "weight": 200}, SIZE_BODY, False)
    ck("200kg 判为超上限", a.handled and "超出" in a.text, a.text[:60])
    # 低于下限
    a = advise_size({"height_cm": 165, "weight": 35}, SIZE_BODY, False)
    ck("35kg 判为低于下限", a.handled and "低于" in a.text, a.text[:60])
    # 没有槽位不硬答
    a = advise_size({}, SIZE_BODY, False)
    ck("无槽位时不作答", not a.handled, a.reason)

    # 偏好检测
    ck("宽松偏好识别", detect_preference("想穿宽松一点"))
    ck("修身偏好不误判", not detect_preference("要修身一点"))

    # 端到端：数字必须是客户给的或尺码表里的
    kb = KnowledgeBase(load_docs("data/kb"))
    agent = Agent(kb, RetrievalConfig())
    table_nums = _numbers(SIZE_BODY)
    cases = [
        ("我165cm 、55kg，想穿宽松一点，这件白色T恤应该选什么码", {"165cm", "55kg"}),
        ("158 47kg 选什么码", {"158cm", "47kg"}),
        ("170cm 58kg 修身一点", {"170cm", "58kg"}),
    ]
    for q, allowed in cases:
        r = agent.reply(q)
        nums = _numbers(r.text)
        bad = {n for n in nums
               if n not in table_nums
               and n not in allowed
               and n not in {x.replace("cm", "") for x in allowed}
               and n not in {x.replace("kg", "") for x in allowed}}
        ck(f"回答数字均有依据: {q[:16]}", not bad, f"可疑数字 {bad}")
        ck(f"答对码数: {q[:16]}", not r.handoff and bool(re.search(r"[SMLX]{1,3} 码", r.text)),
           r.text[:50])

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
