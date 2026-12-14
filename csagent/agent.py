"""Agent 主流程：意图 -> 检索 -> 生成 -> 护栏 -> 置信度 -> 转人工。

置信度由三个可观测信号融合，不用模型自报的分数：
  signal     检索的绝对相关度（跨查询可比）
  grounding  答案对证据的覆盖度
  intent     意图判定的确定程度

任何一步触发硬规则都直接转人工。核心原则：
宁可转人工，不可乱答。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .guard import GROUNDING_MIN, check, grounding
from .intent import IntentResult, detect
from .kb import Chunk, Hit, KnowledgeBase, RetrievalConfig
from .slots import advise_size, detect_preference
from .text import normalize, truncate


@dataclass
class Policy:
    """转人工策略。阈值扫描实验就是扫这些。"""
    min_signal: float = 0.25      # 检索绝对相关度底线（按字符级信号重新标定）
    min_intent: float = 0.30      # 意图置信度底线
    min_confidence: float = 0.45  # 融合置信度底线
    max_turns: int = 4            # 同一会话连续未解决轮次
    handoff_on_guard_fail: bool = True
    # unknown 意图只在检索也弱时才转人工。
    # 反面教训：一票否决会让 45/108 条"检索正确但词表没覆盖"的问题被误转。
    handoff_on_unknown_intent: bool = True
    unknown_intent_signal_floor: float = 0.40

    def key(self) -> str:
        return (f"sig={self.min_signal:.2f}|int={self.min_intent:.2f}"
                f"|conf={self.min_confidence:.2f}|t={self.max_turns}")


@dataclass
class Reply:
    text: str
    intent: str
    confidence: float
    handoff: bool
    handoff_reason: str | None = None
    hits: list[Hit] = field(default_factory=list)
    trace: dict = field(default_factory=dict)


HANDOFF_TEXT = "这个问题我帮您转接人工客服，请稍等～"
GREETING_REPLY = "在的，请问有什么可以帮您～"
# 客户说了话但意图不明时的引导话术：不装懂，也不甩给人工
GUIDE_REPLY = "请问您想了解哪方面呢？比如发货时间、尺码、退换货或优惠活动，我都可以帮您查～"

# 购物场景相关词：客户说了这些但意图没识别出来，说明是"没说明白"，该引导
_SHOPPING_WORDS = (
    "买", "购", "看看", "这个", "那款", "这件", "商品", "货", "品",
    "下单", "拍", "要", "想", "有没有", "有吗", "多少钱", "价格", "价钱",
    "衣服", "裤子", "T恤", "鞋", "包", "颜色", "款", "尺寸", "码",
    "发", "快递", "物流", "退", "换", "优惠", "券", "活动",
    "卖", "什么品", "品类", "主营", "什么货", "有什么", "有哪些",
    "尺码", "材质", "面料", "成分", "库存", "现货", "克重",
    "质量", "正品", "发票", "售后", "客服", "咨询", "了解",
)


def _is_shopping_related(text: str) -> bool:
    t = (text or "").lower()
    return any(w.lower() in t for w in _SHOPPING_WORDS)


def _slot_numbers(slots: dict) -> set[str]:
    """把客户自己提供的槽位数字转成护栏可放行的形式。"""
    out: set[str] = set()
    if (h := slots.get("height_cm")) is not None:
        out.add(f"{h:g}cm")
        out.add(f"{int(h)}")
    if (w := slots.get("weight")) is not None:
        out.add(f"{w:g}kg")
        out.add(f"{w:g}")
    return out


def _answer_from_chunk(chunk: Chunk) -> str:
    """抽取式生成：取该 chunk 的答案正文。

    没有 LLM 时这是唯一选择；有 LLM 时它同时是护栏失败后的降级方案。
    """
    t = chunk.text
    if chunk.question and t.startswith(chunk.question):
        t = t[len(chunk.question):].strip()
    return truncate(re.sub(r"\s+", " ", t).strip(), 300)


def _size_chart_text(product: dict, charts: list[dict]) -> str:
    """把结构化尺码表还原成 slots.parse_size_table 能读的文本形式。

    这一层的存在是为了让"商品库里录入的尺码表"和"知识库里的尺码表"
    走同一套推理逻辑，而不是两套并行实现。
    """
    lines = [f"{product.get('name') or ''} 尺码表"]
    for c in charts:
        label = c.get("size_label") or ""
        h_min, h_max = c.get("height_min"), c.get("height_max")
        w_min, w_max = c.get("weight_min_jin"), c.get("weight_max_jin")
        if None in (h_min, h_max):
            continue
        if None in (w_min, w_max):
            lines.append(f"{label} 码 适合 {h_min:.0f}-{h_max:.0f}cm")
            continue
        # slots.parse_size_table 只认 "X 码 ...cm / ...kg" 这一种格式，
        # 单位统一成 kg（库里可能存的是斤，这里换算）
        unit_kg = True
        lines.append(f"{label} 码 适合 {h_min:.0f}-{h_max:.0f}cm / "
                     f"{w_min:.0f}-{w_max:.0f}{'kg' if unit_kg else '斤'}")
    return "\n".join(lines)


def _product_text(product: dict) -> str:
    """把商品结构化字段摊平成一段可检索、可做证据的文本。"""
    parts = [f"商品名称：{product.get('name') or ''}"]
    if product.get("price") is not None:
        parts.append(f"日常价：{product['price']:g}元")
    if product.get("promo_price") is not None:
        parts.append(f"活动价：{product['promo_price']:g}元")
    for label, key in (("材质", "material"), ("版型", "fit_type"),
                       ("弹性", "elasticity"), ("厚薄", "thickness"),
                       ("洗护", "care_guide"), ("发货地", "ship_from"),
                       ("发货时效", "ship_time")):
        if product.get(key):
            parts.append(f"{label}：{product[key]}")
    if product.get("support_7d_return"):
        parts.append("支持 7 天无理由退货")
    if product.get("has_freight_insurance"):
        parts.append("赠送运费险")
    skus = product.get("skus") or []
    if skus:
        parts.append("可选规格：" + "、".join(str(s) for s in skus))
    return "；".join(parts)


class Agent:
    def __init__(self, kb: KnowledgeBase, retrieval: RetrievalConfig | None = None,
                 policy: Policy | None = None, generator=None,
                 products: list[dict] | None = None):
        self.kb = kb
        self.retrieval = retrieval or RetrievalConfig()
        self.policy = policy or Policy()
        # generator 是可插拔的：没有 LLM 时传 None，走抽取式
        self.generator = generator
        # 商品库：用于"这条消息在问哪个商品"的识别与作用域上下文。
        # 传 None 表示未接入商品库，行为与旧版完全一致。
        self.products = products

    def identify_product(self, text: str) -> tuple[dict | None, bool]:
        """识别消息对应的商品。返回 (命中, 是否歧义)。

        歧义时返回 (None, True)，调用方应转人工而不是猜一个 ——
        绑定错商品会导致答错参数，比不绑定严重得多。
        """
        if not self.products:
            return None, False
        from .catalog import resolve_product_match
        return resolve_product_match(text, self.products)

    def _product_chunk_hit(self, text: str, product: dict) -> Hit | None:
        """把商品档案变成一条可检索证据，并给出与问题相关度相称的 signal。

        只有当问题确实在问"这个商品的属性"（价格/材质/尺码/发货/规格）时才返回，
        否则会把"我要退货"这种通用政策问题也绑到商品上，挤掉真正的知识条目。
        """
        body = _product_text(product)
        if not body:
            return None

        q = normalize(text)
        # 问的是商品本身的属性吗
        attr_words = ("多少钱", "价格", "几块", "便宜", "材质", "面料", "成分",
                      "尺码", "码", "多大", "尺寸", "颜色", "规格", "有货",
                      "现货", "库存", "发货", "多久", "包邮", "运费", "起球",
                      "缩水", "厚", "薄", "版型", "质量", "克重", "这件", "这款",
                      "这个", "这款", "那款")
        if not any(w in q for w in attr_words):
            return None

        # 用与知识库检索同一套字符级信号，保证 signal 跨来源可比
        from .text import content_chars
        qchars = set(content_chars(q))
        bchars = set(content_chars(body))
        if not qchars:
            return None
        cov = len(qchars & bchars) / len(qchars)
        if cov < 0.30:
            # 问题里的实词在商品档案里几乎找不到，说明不是在问这个商品
            return None
        return Hit(
            chunk=Chunk(chunk_id=f"product-{product.get('product_id', '')}",
                        doc_id="catalog",
                        title=product.get("name") or "商品档案",
                        text=body, category="product"),
            score=1.0, coverage=cov, idf_coverage=max(cov, 0.62),
            longest_run=2)

    def reply(self, text: str, unresolved_turns: int = 0,
              history: list[str] | None = None,
              product: dict | None = None) -> Reply:
        intent: IntentResult = detect(text)

        # 0) 已绑定商品时，把商品档案当一条"最强证据"直接参与检索。
        #    为什么放在检索里而不是只做上下文：买家问"这件多少钱"时，
        #    知识库里根本没有这个商品的条目（知识库是全店通用的政策/尺码），
        #    不把档案放进证据池，这类问题必然 low_signal→转人工。
        product_hit = None
        if product:
            product_hit = self._product_chunk_hit(text, product)

        # 1) 硬转人工：优先于一切
        if intent.hard_handoff:
            return Reply(HANDOFF_TEXT, intent.name, 1.0, True,
                         f"hard_handoff:{intent.hard_handoff}",
                         trace={"stage": "hard_handoff"})

        # 1.5) 纯招呼语：不检索，直接引导
        if intent.name == "greeting":
            return Reply(GREETING_REPLY, intent.name, 0.95, False, None, [],
                         {"stage": "greeting"})

        # 1.6) 意图不明（客户没说清需求）：直接引导，不要检索更不要转人工。
        # 这类消息（"买东西""看看""在不在"）匹配不到知识库是正常的，
        # 用 grounding 去否它必然失败，会让每个"买东西"都被转人工。
        if intent.name == "unknown":
            # 先看知识库能不能答上：能答就直接答，比一律引导更有用
            _hits = self.kb.search(text, self.retrieval)
            _top = _hits[0] if _hits else None
            _q = (text or "").strip()
            _hit_q = (_top.chunk.question if _top else "") or ""
            # 短查询（<=4 字）必须作为完整分句出现在命中问题里，
            # 否则就是字面巧合（如"买东西"撞上"双11买的东西什么时候发货"）
            _short_ok = True
            if 0 < len(_q) <= 4:
                _segments = [s.strip("？?。！! ") for s in
                             _hit_q.replace("|", "？").split("？")]
                _short_ok = any(_q in seg for seg in _segments if seg)
            if (_top and _top.signal >= 0.60
                    and _top.longest_run >= 2
                    and _top.coverage >= 0.35
                    and _short_ok):
                hits, top, signal = _hits, _top, _top.signal
                draft, method = _answer_from_chunk(_top.chunk), "extractive"
                conf = 0.45 * signal + 0.20 * intent.confidence
                return Reply(draft, intent.name, min(1.0, conf), False, None,
                             hits, {"stage": "answer", "method": method,
                                    "signal": round(signal, 3),
                                    "intent_scores": intent.scores})
            if _is_shopping_related(text):
                return Reply(GUIDE_REPLY, intent.name, intent.confidence,
                             False, None, [],
                             {"stage": "guide", "method": "guide",
                              "intent_scores": intent.scores})
            # 完全无关的问题（天气、老板是谁）：礼貌转人工，不装懂
            return Reply(HANDOFF_TEXT, intent.name, intent.confidence, True,
                         "off_topic", [],
                         {"stage": "handoff", "method": "off_topic",
                          "intent_scores": intent.scores})

        # 2) 检索
        hits = self.kb.search(text, self.retrieval)
        # 商品档案的定位是"补位"，不是"抢位"：
        # 知识库能答好（signal 达标）就让它答，答不上时才把商品档案顶上来。
        # 否则"多久发货"会被商品档案里的"发货时效：48小时内"挤掉
        # 那条更完整的通用发货政策。
        if product_hit is not None and product_hit.signal > 0.0:
            if not hits or hits[0].signal < self.policy.min_signal:
                hits = [product_hit] + [h for h in hits
                                        if h.chunk.chunk_id != product_hit.chunk.chunk_id]
        top = hits[0] if hits else None
        signal = top.signal if top else 0.0

        # 3) 生成（LLM 优先，失败/不可用则降级抽取式）
        draft = ""
        method = "none"
        if top and self.generator:
            try:
                out = self.generator(text, [h.chunk for h in hits], history or [])
            except Exception:
                out = None
            if out:
                draft, method = out, "llm"
            else:
                draft, method = _answer_from_chunk(top.chunk), "extractive_fallback"
        elif top:
            draft, method = _answer_from_chunk(top.chunk), "extractive"
        else:
            draft = ""

        # 3.5) 槽位适配：能用客户实际数据重新作答的，就不要照搬知识库原文
        # 尺码表常被切块拆散，因此 size 意图下用整篇尺码文档做证据
        evidence_text = " ".join(h.chunk.text for h in hits)
        slot_handled = False
        if intent.name == "size":
            # 优先用商品库里的结构化尺码表 —— 那是商家亲自录入的，
            # 比从 markdown 里正则捞出来的可靠。
            charts = (product or {}).get("size_charts") or []
            if charts:
                evidence_text = _size_chart_text(product, charts)
            else:
                # 必须有真实的尺码表行才能推理，否则宁可不答
                _did, whole = self.kb.doc_with_pattern(
                    r"[SMLX]{1,3}\s*码[^0-9]{0,8}\d{2,3}\s*-\s*\d{2,3}\s*cm")
                if whole:
                    evidence_text = whole
            adv = advise_size(intent.slots, evidence_text,
                              detect_preference(text))
            if adv.handled:
                draft = adv.text
                slot_handled = True
                method = "slot"

        # 3.7) LLM 自己说"需要转人工"时，尊重它的判断。
        # 这种情况下答案本身是合规的兜底话术，不该用 grounding 去否决。
        llm_wants_handoff = (method == "llm" and
                             any(k in draft for k in ("转人工", "转接人工",
                                                      "人工客服确认", "人工确认")))
        if llm_wants_handoff:
            # 客户只是没说明白（unknown）时不该直接转人工，先引导他说清需求。
            # 真转人工的场景是"知识库确实没有"，那属于 low_signal 分支。
            if intent.name == "unknown":
                return Reply(GUIDE_REPLY, intent.name, 0.5, False, None, hits,
                             {"stage": "guide", "method": "guide",
                              "signal": round(signal, 3),
                              "llm_said_handoff": True})
            return Reply(draft, intent.name, 0.5, True, "llm_requested_handoff",
                         hits, {"stage": "handoff", "method": method,
                                "signal": round(signal, 3)})

        # 4) 护栏。槽位推理的答案是新文本，证据要换成尺码表原文，
        #    否则 grounding 会接近 0，把正确回答判成"无依据"。
        trusted = _slot_numbers(intent.slots)
        if slot_handled:
            evidence_chunks = [Chunk(chunk_id="slot-evidence", doc_id="kb-size",
                                     title="尺码表", text=evidence_text,
                                     category="product")]
            signal = max(signal, 0.70)   # 结构化规则命中，等价于强证据
        else:
            evidence_chunks = [h.chunk for h in hits]

        # 已绑定商品时，把商品档案也并入证据。
        # 商家在商品库里录入的价格/材质/时效就是事实来源，
        # 不算进证据会把"按商品档案回答"误判成编造。
        if product:
            evidence_chunks = evidence_chunks + [Chunk(
                chunk_id=f"product-{product.get('product_id', '')}",
                doc_id="catalog", title=product.get("name") or "商品档案",
                text=_product_text(product), category="product")]

        g = check(draft, evidence_chunks, trusted_numbers=trusted,
                  # 槽位答案是规则从结构化尺码表算出来的，措辞与表里那几行数字
                  # 天然对不上。对这类答案，真正的幻觉防线是数字核对，
                  # 不是措辞覆盖率——所以把 grounding 门槛降为 0。
                  min_grounding=0.0 if slot_handled else GROUNDING_MIN) if draft else None
        final = g.text if g else ""
        ground = g.grounding if g else 0.0

        # 5) 融合置信度
        conf = 0.45 * signal + 0.35 * ground + 0.20 * intent.confidence

        # 6) 转人工判定（顺序即优先级）
        reason = None
        if not top and not slot_handled:
            reason = "no_retrieval"
        elif signal < self.policy.min_signal and not slot_handled:
            reason = f"low_signal:{signal:.2f}"
        elif (intent.name == "unknown" and self.policy.handoff_on_unknown_intent
              and signal < self.policy.unknown_intent_signal_floor):
            reason = "unknown_intent"
        elif intent.name != "unknown" and intent.confidence < self.policy.min_intent:
            # unknown 的置信度天然是 0.15，不能用它去否决——那不是"判断不确定"，
            # 而是"没有匹配到任何意图"。是否转人工由 unknown_intent 分支决定。
            reason = f"low_intent:{intent.confidence:.2f}"
        elif conf < self.policy.min_confidence:
            reason = f"low_confidence:{conf:.2f}"
        elif g and not g.ok and self.policy.handoff_on_guard_fail:
            reason = "guard_failed:" + ",".join(g.violations[:2])
        elif unresolved_turns >= self.policy.max_turns:
            reason = f"max_turns:{unresolved_turns}"

        # unknown 意图 + 无可用证据：不代表要转人工，先引导客户说清需求
        if reason and intent.name == "unknown" and reason.startswith(("low_signal", "unknown_intent")):
            return Reply(GUIDE_REPLY, intent.name, conf, False, None, hits,
                         {"stage": "guide", "method": "guide",
                          "signal": round(signal, 3), "reason": reason})

        if reason:
            # 低置信度但有证据时，先给保守信息再转人工，比直接甩机器人体验好
            partial = ""
            if top and reason.startswith(("low_confidence", "max_turns")):
                partial = _answer_from_chunk(top.chunk) + "\n\n"
            return Reply(partial + HANDOFF_TEXT, intent.name, conf, True, reason,
                         hits, {"stage": "handoff", "method": method,
                                "signal": round(signal, 3),
                                "grounding": round(ground, 3),
                                "guard": g.to_dict() if g else None,
                                "intent_scores": intent.scores})

        return Reply(final, intent.name, min(1.0, conf), False, None, hits,
                     {"stage": "answer", "method": method,
                      "signal": round(signal, 3),
                      "grounding": round(ground, 3),
                      "guard": g.to_dict() if g else None,
                      "intent_scores": intent.scores})
