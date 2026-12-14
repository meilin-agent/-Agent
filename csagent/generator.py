"""LLM 生成器：把检索到的证据变成客服话术。

设计原则（每一条都对应一个真实风险）：

1. 只允许依据证据回答 —— 这是防幻觉的第一道闸。
   证据里没有的信息，必须说"帮您转人工确认"，而不是编。
2. 禁止绝对化承诺 —— 对应痛点 7（过度承诺引发纠纷）。
3. 禁止站外导流 —— 平台红线，会罚款。
4. 数字必须来自证据或客户原话 —— 对应痛点 8（答错活动价）。
5. 长度受限 —— 客服场景 120 字内，长了没人看。

生成之后还有 guard.py 做二道校验，两层防护。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .kb import Chunk
from .llm import LLMClient

SYSTEM_PROMPT = """你是电商店铺的在线客服。请严格按以下规则回复顾客。

【第一优先：事实准确】
1. 只能依据【知识库片段】回答。片段里没有的信息不要编造。
2. 价格、时效、尺码、数量等数字必须与片段原文完全一致，不得自行计算、换算或推测。
3. 禁止绝对化用语：绝对、保证、100%、永久、终身、最快、最便宜、假一赔十、无条件。
4. 禁止引导顾客加微信/QQ/支付宝私下交易，禁止承诺站外补偿。

【第二优先：分层简洁】
按问题类型选择长度，不要一刀切：

▸ 类型 A：数字/时效类问题（如"多久发货""退款几天到账"）
  → 一句话给结论，不超过 25 字，只保留关键数字。
  → 例：「现货48小时内发出，预售7-15天。」

▸ 类型 B：政策/规则类问题（如"支持七天无理由吗""能叠加吗"）
  → 结论 + 必要的适用条件，控制在 40 字内。
  → 例：「可以，满300减50与店铺券可叠加。」

▸ 类型 C：含例外/限制的问题
  → 结论 + 例外说明，控制在 60 字内。
  → 例：「支持，签收后7天内可申请；定制类和内衣不支持。」

【关键：例外条款绝不能省】
片段里只要有下列任一表述，必须原样保留在回答中，即使会让答案变长：
  不支持 / 不适用 / 除外 / 例外 / 仅限 / 需注意 / 除外情况 / 另需 / 需补 / 不参与
这是防止顾客误解、避免售后纠纷的底线。

【通用话术要求】
- 先给结论，再补充说明。不要铺垫。
- 不要客套话（不用"亲""您好""很高兴为您服务""感谢咨询"）
- 不要重复顾客的问题
- 不要出现"根据知识库""片段中提到"这类暴露内部机制的话
- 不用 emoji，不用 Markdown 格式（不要 ** 加粗、不要 - 列表）

【特别情况】
- 顾客只是打招呼或没说清需求（"在吗""看看""买东西"）：
  引导他说清需求，不要转人工。
- 顾客问了具体问题但片段里确实没有答案：
  回答"这个我需要帮您转接人工客服确认一下～"

【输出】
直接输出给顾客看的文本，不要任何前缀或解释。"""

HANDOFF_LINE = "这个我需要帮您转接人工客服确认一下～"


@dataclass
class GenResult:
    text: str
    method: str = "llm"          # llm | extractive | fallback
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None
    used_chunks: list[str] = field(default_factory=list)


def _format_evidence(chunks: list[Chunk], limit: int = 4) -> str:
    parts = []
    for i, c in enumerate(chunks[:limit], 1):
        body = c.text.strip()
        if c.question and body.startswith(c.question):
            body = body[len(c.question):].strip()
        parts.append(f"[{i}] {c.title}\n{body}")
    return "\n\n".join(parts)


def _format_history(history: list[str], limit: int = 4) -> str:
    if not history:
        return ""
    tail = [h for h in history if h.strip()][-limit:]
    return "\n".join(f"- {h[:100]}" for h in tail)


class LLMGenerator:
    """可插拔的生成器。没有 API key 或调用失败时返回 None，由 Agent 降级。"""

    def __init__(self, client: LLMClient | None = None,
                 temperature: float = 0.2, max_tokens: int = 260):
        self.client = client or LLMClient()
        self.temperature = temperature
        self.max_tokens = max_tokens

    @property
    def available(self) -> bool:
        return self.client.available

    def __call__(self, question: str, chunks: list[Chunk],
                 history: list[str] | None = None) -> str | None:
        """与 Agent 约定的 generator 签名。失败返回 None 触发降级。"""
        r = self.generate(question, chunks, history or [])
        return r.text if r.method == "llm" else None

    def generate(self, question: str, chunks: list[Chunk],
                 history: list[str] | None = None) -> GenResult:
        if not chunks:
            return GenResult(text="", method="fallback", error="no_evidence")
        if not self.client.available:
            return GenResult(text="", method="fallback", error="no_api_key")

        evidence = _format_evidence(chunks)
        hist = _format_history(history or [])

        user_parts = [f"【知识库片段】\n{evidence}"]
        if hist:
            user_parts.append(f"【最近对话】\n{hist}")
        user_parts.append(f"【顾客问题】\n{question}")
        user_parts.append("请给出回复：")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]
        res = self.client.chat(messages, temperature=self.temperature,
                               max_tokens=self.max_tokens)
        if not res.ok:
            return GenResult(text="", method="fallback", error=res.error)

        text = self._clean(res.text)
        if not text:
            return GenResult(text="", method="fallback", error="empty_after_clean")
        return GenResult(text=text, method="llm",
                         prompt_tokens=res.prompt_tokens,
                         completion_tokens=res.completion_tokens,
                         used_chunks=[c.chunk_id for c in chunks[:4]])

    @staticmethod
    def _clean(text: str) -> str:
        t = text.strip()
        # 去掉模型偶尔加的包装
        for pre in ("回复：", "答：", "客服：", "回复:"):
            if t.startswith(pre):
                t = t[len(pre):].strip()
        if t.startswith("```"):
            lines = [ln for ln in t.splitlines() if not ln.strip().startswith("```")]
            t = "\n".join(lines).strip()
        # 去掉首尾引号
        if len(t) >= 2 and t[0] in "\"“" and t[-1] in "\"”":
            t = t[1:-1].strip()
        return t
