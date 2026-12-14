"""意图识别 + 槽位抽取。

为什么规则优先而不是直接上 LLM：
- 客服意图集很小（十来个），规则能覆盖绝大多数；
- 零延迟、零成本、可单测、可解释；
- LLM 适合做兜底，不适合做第一道。

强转人工单独走一条路，不参与意图竞争——投诉/转人工必须在任何
置信度判断之前拦截，否则会被"看起来像 policy 问题"吞掉。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text import normalize

# 意图 -> (关键词, 权重)
RULES: dict[str, list[tuple[str, float]]] = {
    "logistics": [
        ("物流", 1.0), ("快递", 1.0), ("到哪", 1.2), ("单号", 1.2), ("派送", 1.0),
        ("签收", 1.0), ("没收到", 1.2), ("运输", 0.8), ("中转", 1.0), ("联系不上", 0.8),
    ],
    "shipment": [
        ("发货", 1.2), ("还没发", 1.4), ("出库", 1.2), ("催", 1.2), ("寄出", 1.0),
        ("什么时候发", 1.4), ("尽快", 0.8), ("拍下", 0.6), ("两天", 0.6),
        ("加急", 1.4), ("优先", 1.2), ("快点发", 1.4), ("能发走", 1.2),
        ("什么时候收", 1.2), ("几天能到", 1.2), ("能收到", 1.0),
    ],
    "size": [
        ("尺码", 1.2), ("尺寸", 1.2), ("码数", 1.0), ("偏大", 1.2), ("偏小", 1.2),
        ("身高", 1.0), ("体重", 1.0), ("穿哪个", 1.4), ("换码", 1.4), ("大一号", 1.0),
        ("小一码", 1.0), ("版型", 1.0), ("宽松", 0.8), ("胸围", 1.0),
        ("微胖", 1.4), ("偏胖", 1.4), ("加大码", 1.4), ("哪个码", 1.2),
        ("修身", 1.0), ("xxl", 1.2), ("xl", 1.0),
    ],
    "after_sales": [
        ("退货", 1.2), ("退款", 1.2), ("换货", 1.2), ("售后", 1.0), ("无理由", 1.2),
        ("破损", 1.2), ("压坏", 1.2), ("少发", 1.2), ("漏发", 1.2), ("吊牌", 0.8),
        ("运费", 0.8), ("退回来", 1.0), ("能退", 1.2), ("发错", 1.4),
        ("验收", 1.2), ("入库", 1.2), ("只收到", 1.2), ("退的流程", 1.4),
        ("压扁", 1.4), ("能换", 1.2), ("换小", 1.4), ("换码", 1.2),
        ("钱几天", 1.2), ("退款", 1.2), ("不想要", 1.0),
    ],
    "policy": [
        ("发票", 1.4), ("开票", 1.4), ("包邮", 1.2), ("正品", 1.2), ("真货", 1.0),
        ("假货", 1.2), ("山寨", 1.4), ("保修", 1.0), ("运费险", 1.0),
        ("支付", 1.4), ("付款", 1.2), ("货到付款", 1.4), ("到付", 1.4),
        ("地址", 1.2), ("改地址", 1.4), ("取消订单", 1.4), ("价保", 1.4),
        ("价格保护", 1.4), ("几点", 1.0), ("上班", 1.0), ("在线时间", 1.4),
        ("会员", 1.2), ("权益", 1.2), ("积分", 1.2),
    ],
    "promotion": [
        ("优惠", 1.2), ("满减", 1.4), ("券", 1.0), ("活动", 1.0), ("叠加", 1.4),
        ("定金", 1.4), ("尾款", 1.4), ("凑单", 1.4), ("补差价", 1.2), ("降价", 1.2),
        ("折扣", 1.0), ("便宜", 0.8), ("凑", 0.8), ("秒杀", 1.4), ("能减", 1.2),
        ("用券", 1.2), ("能一起用", 1.2),
    ],
    "product": [
        ("材质", 1.4), ("面料", 1.4), ("成分", 1.0), ("掉色", 1.2), ("缩水", 1.2),
        ("现货", 1.2), ("有货", 1.2), ("库存", 1.0), ("多重", 1.0), ("重量", 1.0),
        ("季节", 1.0), ("怎么洗", 1.2), ("纯棉", 1.2), ("防伪", 1.2),
        ("起球", 1.4), ("异味", 1.4), ("料子", 1.4), ("克", 0.8), ("授权", 1.2),
        ("有味", 1.4), ("味道", 1.2),
    ],
}

    # 结构化信号：比关键词更可靠，优先加权
REGEX_RULES: list[tuple[str, str, float]] = [
    ("size", r"\d{2,3}\s*(?:cm|厘米)", 0.8),
    ("size", r"\d{2,3}\s*(?:kg|公斤|斤)", 0.8),
    ("size", r"[smlx]{1,3}\s*码", 0.8),
    # 口语化"穿多大 / 穿什么码 / 多大码 / 几码 / 适合多大"：没有码数字母也要识别
    ("size", r"(?:穿|选|买|要)\s*(?:多大|什么码|几码|哪个码|多少码)", 1.4),
    ("size", r"多大(?:的)?码|什么码数|哪个码数", 1.2),
    # 「165 120」这种连写本身就属于尺码场景
    ("size", r"(?<![\d.])1[4-9]\d\s*[/,，、\s]\s*\d{2,3}(?!\d)", 1.0),
    ("shipment", r"\d+\s*天.*(?:发|寄|到)", 0.6),
    ("promotion", r"\d\s*折", 0.8),
    ("promotion", r"满\s*\d+", 0.8),
    ("after_sales", r"退(?:款|货|换)", 0.8),
    ("logistics", r"(?:到|收)哪", 0.6),
    ("policy", r"(?:会员|积分|价保|价格保护)", 0.8),
    ("policy", r"(?:地址|收货信息)", 0.6),
    ("policy", r"(?:支付|付款|到付|货到付款)", 0.8),
    ("after_sales", r"(?:换|退).{0,3}码", 0.8),
    ("promotion", r"(?:秒杀|补贴)", 0.8),
]

# 强转人工：命中即转，不看置信度
HARD_HANDOFF = [
    (r"转人工|找人工|人工客服|真人", "explicit_request"),
    (r"投诉|12315|315|举报|曝光|起诉|律师", "complaint_escalation"),
    (r"诈骗|欺诈|假货.*赔|骗子", "fraud_allegation"),
]

COMPLAINT_HINTS = ("太差", "垃圾", "气死", "差劲", "恶心", "坑人", "骗人")

# 纯招呼语：没有业务信息，应回固定话术引导，而不是转人工
GREETING_PATTERNS = [
    r"^在吗[?？。!！]*$", r"^在不在[?？。!！]*$", r"^你好[?？。!！]*$",
    r"^您好[?？。!！]*$", r"^hi[!！.。]*$", r"^有人吗[?？。!！]*$",
    r"^在么[?？。!！]*$", r"^亲[?？。!！]*$",
]


@dataclass
class IntentResult:
    name: str
    confidence: float
    scores: dict[str, float] = field(default_factory=dict)
    slots: dict[str, object] = field(default_factory=dict)
    hard_handoff: str | None = None


def extract_slots(text: str) -> dict[str, object]:
    t = normalize(text)
    slots: dict[str, object] = {}
    if m := re.search(r"(\d{2,3})\s*(?:cm|厘米)", t):
        slots["height_cm"] = int(m.group(1))
    if m := re.search(r"(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|斤)", t):
        w = float(m.group(1))
        if "斤" in m.group(0):
            w = w / 2          # 斤 -> kg
        slots["weight"] = w

    # 口语化的「身高 体重」连写：165 120 / 165，120 / 165/120 / 1米65 120斤
    #
    # 这是最常见的一种问法，也最容易漏：客户不会写"165cm 60kg"，
    # 他们写"165 120穿多大码"。原来的实现要求"无单位身高必须已有体重"
    # 才启用，且体重必须带单位，结果是这类问法一律抽不到槽位，
    # 直接掉进 unknown -> 引导话术，尺码推理完全失效。
    if "height_cm" not in slots or "weight" not in slots:
        m = re.search(
            r"(?<![\d.])(1[4-9]\d)\s*(?:cm|厘米)?\s*[/,，、\s]\s*(\d{2,3})(?!\d)", t)
        if m:
            h, w2 = int(m.group(1)), float(m.group(2))
            # 75 以上按斤算（120斤=60kg），以下按公斤算（120kg 是异常值）
            w_kg = w2 / 2 if w2 >= 75 else w2
            if 30 <= w_kg <= 200:
                slots.setdefault("height_cm", h)
                slots.setdefault("weight", w_kg)
    # 1米65 这种写法
    if "height_cm" not in slots:
        m = re.search(r"(?<!\d)1\s*[米.]\s*([4-9]\d)(?!\d)", t)
        if m:
            slots["height_cm"] = 100 + int(m.group(1))

    # 无单位身高：客户常说"165 50kg"，前面那个三位数就是身高。
    # 现在不再强制要求"已有体重"，改为要求身高值落在合理区间，
    # 否则"满300减50"里的 300 会被误认成身高。
    if "height_cm" not in slots:
        m = re.search(r"(?<![\d.])(1[4-9]\d)\s*(?:cm|厘米)?\s*(?=[,，、\s]|$)", t)
        if m and ("weight" in slots or "码" in t or "尺码" in t):
            slots["height_cm"] = int(m.group(1))
    if m := re.search(r"[smlx]{1,3}\s*码", t):
        slots["size_code"] = m.group(0).upper().replace("码", "").strip()
    if m := re.search(r"满\s*(\d+)", t):
        slots["threshold"] = int(m.group(1))
    if m := re.search(r"(\d(?:\.\d)?)\s*折", t):
        slots["discount"] = float(m.group(1))
    if m := re.search(r"(?:订单号|单号)[:：\s]*([0-9a-zA-Z]{8,})", t):
        slots["order_id"] = m.group(1)
    return slots


def detect(text: str) -> IntentResult:
    t = normalize(text)

    for pat in GREETING_PATTERNS:
        if re.match(pat, t):
            return IntentResult("greeting", 0.95, {"greeting": 1.0}, {}, None)

    for pat, reason in HARD_HANDOFF:
        if re.search(pat, t):
            return IntentResult("handoff", 1.0, {"hard": 1.0}, extract_slots(text), reason)

    scores: dict[str, float] = {}
    for name, kws in RULES.items():
        s = sum(w for kw, w in kws if kw in t)
        if s > 0:
            scores[name] = scores.get(name, 0.0) + s
    for name, pat, w in REGEX_RULES:
        if re.search(pat, t):
            scores[name] = scores.get(name, 0.0) + w

    # 情绪词：不单独成意图，但把分数推向工伤类意图
    if any(h in t for h in COMPLAINT_HINTS):
        scores["after_sales"] = scores.get("after_sales", 0.0) + 0.8

    if not scores:
        return IntentResult("unknown", 0.15, {}, extract_slots(text))

    best = max(scores, key=scores.get)
    total = sum(scores.values())
    # 置信度同时考虑"绝对强度"和"领先优势"：
    # 只有一个弱关键词命中时不该给高置信度
    strength = min(1.0, scores[best] / 2.5)
    margin = scores[best] / total
    conf = 0.6 * strength + 0.4 * margin
    return IntentResult(best, round(min(0.99, conf), 3), scores, extract_slots(text))
