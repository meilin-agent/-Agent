"""合规护栏自检：可配置词库、strict 分级、同句否定豁免、原地软化。

这套自检锁定的是"护栏不能既漏拦又误伤"这件难事：
- 漏拦：站外导流没被抓住 -> 平台罚款。
- 误伤："不会起球"被当成绝对化承诺 -> 正常话术发不出去。

三条规则要点：
1. strict=true（站外导流/手机号）**不允许**否定词豁免。
2. 普通规则允许**同小句内**否定词豁免，且不跨句。
3. 命中后原地软化，不整段丢弃。
"""
from __future__ import annotations

import os
import sys

from csagent.guard import (DEFAULT_RULES, check, detect_high_risk, load_rules,
                           save_rules, scan)
from csagent.kb import Chunk

RULES_FILE = "data/kb/forbidden_words.json"


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    backup = None
    if os.path.exists(RULES_FILE):
        with open(RULES_FILE, encoding="utf-8") as f:
            backup = f.read()

    try:
        rules = load_rules(force=True)
        ck("默认规则可加载", bool(rules.get("overpromise_patterns")))
        ck("默认规则含 strict 项",
           any(p.get("strict") for p in rules["overpromise_patterns"]))

        # ------------------------------------------------------ 站外导流（strict）
        r = scan("亲，加我微信详聊")
        ck("站外导流被拦", not r["passed"], str(r["hits"]))
        ck("命中标签正确",
           any("站外导流" in h["label"] for h in r["hits"]), str(r["hits"]))

        r = scan("不能加微信哦")
        ck("strict 规则不容否定豁免", not r["passed"], str(r["hits"]))

        r = scan("联系电话 13812345678")
        ck("手机号被拦", not r["passed"], str(r["hits"]))

        r = scan("加我QQ聊")
        ck("QQ 导流被拦", not r["passed"], str(r["hits"]))

        # ------------------------------------------------------ 否定豁免
        r = scan("这款不会起球，也不会缩水")
        ck("否定句不误伤绝对化", r["passed"], str(r["hits"]))

        r = scan("绝对不会起球")
        ck("真正绝对化仍被拦", not r["passed"], str(r["hits"]))

        r = scan("保证明天发出")
        ck("绝对化时效承诺被拦", not r["passed"], str(r["hits"]))

        # ------------------------------------------------------ 原地软化
        r = scan("亲，加我微信给您优惠")
        ck("违规片段被软化标记",
           "【需核实:" in r["sanitized_reply"], r["sanitized_reply"][:60])
        ck("软化后仍可读",
           "亲" in r["sanitized_reply"] and "优惠" in r["sanitized_reply"],
           r["sanitized_reply"][:60])

        # ------------------------------------------------------ 高危转人工
        hit, kws = detect_high_risk("我要去12315投诉你们")
        ck("高危词命中", hit, str(kws))
        hit2, _ = detect_high_risk("多久发货")
        ck("普通问题不误判", not hit2)

        # ------------------------------------------------------ 证据与数字
        ev = [Chunk("a1", "d", "发货", "现货商品付款后 48 小时内发出")]
        g = check("48 小时内发出", ev)
        ck("有依据的答案通过", g.ok, str(g.violations))

        g2 = check("保证 3 天内必到", ev)
        ck("编造数字被拦",
           not g2.ok and any("编造数字" in v for v in g2.violations),
           str(g2.violations))

        g3 = check("质量问题我们承担运费", ev)
        ck("跨主题作答被拦",
           not g3.ok and any("证据支持不足" in v for v in g3.violations),
           str(g3.violations))

        # trusted_numbers：客户自己说的身高体重要放行
        ev2 = [Chunk("a2", "d", "尺码", "M 码适合 155-160cm")]
        g4 = check("您身高 165cm 建议选 L 码", ev2,
                   trusted_numbers={"165cm", "165"})
        ck("客户自述数字不被判编造",
           not any("编造数字" in v for v in g4.violations), str(g4.violations))

        # ------------------------------------------------------ 规则可维护
        custom = {"overpromise_patterns": [
            {"label": "自定义红线", "strict": True, "pattern": "违规测试词"}],
            "high_risk_handoff_keywords": ["自定义高危"]}
        save_rules(custom)
        r = scan("这里含违规测试词")
        ck("自定义规则生效", not r["passed"], str(r["hits"]))
        r2 = scan("加我微信")
        ck("自定义规则替换了默认规则",
           r2["passed"], str(r2["hits"]))
        hit, _ = detect_high_risk("自定义高危场景")
        ck("自定义高危词生效", hit)

        # 恢复默认
        save_rules(DEFAULT_RULES)
        r3 = scan("加我微信")
        ck("恢复默认后重新拦截", not r3["passed"], str(r3["hits"]))
    finally:
        if backup is not None:
            with open(RULES_FILE, "w", encoding="utf-8") as f:
                f.write(backup)
        elif os.path.exists(RULES_FILE):
            os.remove(RULES_FILE)

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
