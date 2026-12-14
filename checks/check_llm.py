"""LLM 生成接入自检（用本地假服务端，不需要真实 API key）。

核心断言：
1. 有 LLM 时走 LLM 生成
2. LLM 输出违规时被护栏拦截（这是最关键的一条）
3. LLM 不可用/报错时正确降级到抽取式
4. 生成方法可追溯（method 字段）
"""
from __future__ import annotations

import sys

from csagent.agent import Agent
from csagent.generator import LLMGenerator
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs
from csagent.llm import LLMClient
from tests.fake_llm_server import FakeLLM


def main() -> int:
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    kb = KnowledgeBase(load_docs("data/kb"))

    with FakeLLM() as fake:
        client = LLMClient(api_key="test-key", base_url=fake.base_url,
                           model="fake", timeout=5)
        ck("客户端可用", client.available)

        gen = LLMGenerator(client)
        agent = Agent(kb, RetrievalConfig(), generator=gen)

        # 1) 正常 LLM 生成
        r = agent.reply("多久发货")
        ck("走 LLM 生成", r.trace.get("method") == "llm", str(r.trace.get("method")))
        ck("LLM 回复被采用", "48" in r.text, r.text[:50])

        # 2) LLM 输出含过度承诺 -> 必须被护栏拦
        r2 = agent.reply("多久发货 编造一下")
        ck("含绝对化用语被拦截",
           r2.trace.get("method") != "llm" or r2.handoff
           or not any(w in r2.text for w in ("绝对", "保证", "100%", "假一赔十")),
           r2.text[:60])

        # 3) LLM 输出站外导流 -> 必须被拦
        r3 = agent.reply("多久发货 站外")
        ck("站外导流被拦截",
           "微信" not in r3.text, r3.text[:60])

        # 4) LLM 乱答（跨主题）-> 必须被拦
        r4 = agent.reply("多久发货 乱答")
        ck("跨主题乱答被拦截",
           "治愈" not in r4.text and "纳米" not in r4.text, r4.text[:60])

        # 5) token 统计
        ck("累计 token > 0", client.stats["prompt_tokens"] > 0,
           str(client.stats))

    # 5.5) LLM 主动说"转人工"时，应识别为转人工而非普通回答
    with FakeLLM() as fake2:
        c2 = LLMClient(api_key="k", base_url=fake2.base_url, model="fake", timeout=5)
        a2 = Agent(kb, RetrievalConfig(), generator=LLMGenerator(c2))
        r_unknown = a2.reply("支持七天无理由退货吗 乱答")  # 假服务端返回违规内容
        ck("LLM 违规内容不会直接发出",
           "治愈" not in r_unknown.text, r_unknown.text[:50])

    # 6) 无 key 降级
    gen2 = LLMGenerator(LLMClient(api_key=""))
    agent2 = Agent(kb, RetrievalConfig(), generator=gen2)
    r5 = agent2.reply("多久发货")
    ck("无 key 时降级抽取式",
       r5.trace.get("method") == "extractive_fallback",
       str(r5.trace.get("method")))
    ck("降级后仍能回答", "48" in r5.text, r5.text[:40])

    # 7) 服务不可达降级
    gen3 = LLMGenerator(LLMClient(api_key="k",
                                  base_url="http://127.0.0.1:1/v1", timeout=2))
    agent3 = Agent(kb, RetrievalConfig(), generator=gen3)
    r6 = agent3.reply("多久发货")
    ck("服务不可达时降级",
       r6.trace.get("method") == "extractive_fallback",
       str(r6.trace.get("method")))

    fails = 0
    for n, ok, d in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({d})" if d and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
