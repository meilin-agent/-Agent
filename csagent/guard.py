"""输出护栏：防止编造和过度承诺。

对应痛点 7（承诺口径不统一引发纠纷）和痛点 8（答错活动规则）。

四类检查：
1. 编造数字   —— 回复里的价格/时效必须能在证据中找到（最容易被忽略，也最危险）
2. 绝对化用语 —— "保证""100%""永久"等
3. 站外导流   —— 加微信、私下转账
4. 证据支撑   —— 答案实词必须被证据覆盖

关键细节（都是踩坑后的结论）：
- "100%" 出现在"100% 精梳棉"里是合法事实，不能无脑拦，必须结合语境。
- 违规规则分**严格/普通**两级。站外导流与手机号是平台红线，
  即使前面有"不能/不得"也不放行（"不能加微信"里也有"微信"，
  但这句话本身就在引导站外）。
- 普通规则允许**同小句内**否定词豁免："不会起球"不该被"绝对化承诺"误伤。
  只取命中前 8 字符里最后一个标点之后的部分，避免跨句豁免。
- 命中后**原地软化**为【需核实:xxx】而不是整段丢弃，保留可读性并强制人工看。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from .kb import Chunk
from .text import normalize

# 默认规则文件位置。运营可在网页端编辑，不必改代码。
GUARD_FILE = "data/kb/forbidden_words.json"

# 绝对化承诺（出现即拦）
OVER_PROMISE = [
    "绝对", "一定能", "保证能", "包退包换", "永久有效", "终身", "绝不",
    "最快", "当天必到", "无条件退", "假一赔十", "假一赔百", "永不",
    "最便宜", "全网最低", "第一品牌",
]

# "100%"只有在承诺语境里才算违规；成分/纯度描述是合法事实
_ABS_PATTERNS = [
    r"(?:百分之百|100\s*%)\s*(?:保证|有效|能|可以|不会|正品|退款|退货|解决|放心|满意)",
    r"(?:保证|承诺)\s*(?:退款|退换|到货|赔偿|最低价)",
]

OFF_PLATFORM = ["加微信", "加v", "加qq", "支付宝转账", "私下交易", "微信支付", "银行卡转账"]

# 否定词：普通规则在"同小句内"出现这些词时豁免
NEGATION_PREFIXES = (
    "无法", "不能", "没法", "很难", "难以", "不做", "不会", "并非",
    "避免", "不可", "不敢", "不承诺", "不支持", "不接受",
)

# 数字抽取：价格与时效必须与证据核对
_PRICE_RE = re.compile(r"(?:¥|￥)?\s*(\d+(?:\.\d+)?)\s*(?:元|块)")
# 支持区间：45-50kg 要同时产出 45kg 和 50kg，否则"45kg"会被误判成编造
_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)(?:\s*[-~到]\s*(\d+(?:\.\d+)?))?\s*"
    r"(天|日|小时|个工作日|cm|厘米|kg|公斤|克|g|ml|折|%|码)")

GROUNDING_MIN = 0.35   # 答案实词被证据覆盖的最低比例


@dataclass
class GuardResult:
    ok: bool
    text: str
    violations: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    grounding: float = 0.0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "violations": list(self.violations),
                "unsupported": list(self.unsupported),
                "grounding": round(self.grounding, 3)}


# ---------------------------------------------------------------- 可配置规则

DEFAULT_RULES: dict = {
    "overpromise_patterns": [
        {"label": "站外导流红线", "strict": True,
         "pattern": r"(加我|加一下|联系|搜|扫|发我|私聊)?[\u4e00-\u9fff]{0,2}"
                    r"(微信|微信号|V信|v信|vx|VX|威信|企微|企业微信|扣扣|QQ|qq|"
                    r"二维码|微店|私下转账|支付宝转账)"},
        {"label": "站外手机号红线", "strict": True,
         "pattern": r"(?<!\d)1[3-9]\d{9}(?!\d)"},
        {"label": "绝对化品质承诺",
         "pattern": r"(绝对|百分百|100%|永|肯定|保证)不会?(起球|缩水|褪色|掉色|变形)"},
        {"label": "绝对化发货时效承诺",
         "pattern": r"(保证|肯定|一定|必须)(今天|今晚|当天|明天)能?(发出?|送到|到达)"},
        {"label": "越界赔付承诺",
         "pattern": r"(无条件|全部|全额)(包赔|承担所有|倒贴|补偿)"},
    ],
    "high_risk_handoff_keywords": [
        "12315", "工商", "消协", "投诉", "举报", "起诉", "差评", "曝光",
        "仅退款", "平台介入", "假一赔", "假货", "虚假发货", "破损",
        "发错货", "漏发", "少发", "转人工", "找人工", "人工客服",
        "赔偿", "索赔", "赔钱", "退全款", "吊牌剪了",
    ],
}

_rules_cache: dict | None = None


def load_rules(force: bool = False) -> dict:
    """读取护栏规则。文件缺失或损坏时回落默认值（不让护栏能力因此消失）。"""
    global _rules_cache
    if _rules_cache is not None and not force:
        return _rules_cache
    rules = {k: (list(v) if isinstance(v, list) else v)
             for k, v in DEFAULT_RULES.items()}
    if os.path.exists(GUARD_FILE):
        try:
            with open(GUARD_FILE, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for key in ("overpromise_patterns", "high_risk_handoff_keywords"):
                    if isinstance(raw.get(key), list) and raw[key]:
                        rules[key] = raw[key]
        except Exception:
            pass
    _rules_cache = rules
    return rules


def save_rules(rules: dict) -> dict:
    """保存规则（网页端编辑入口用）。"""
    global _rules_cache
    os.makedirs(os.path.dirname(GUARD_FILE), exist_ok=True)
    with open(GUARD_FILE, "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)
    _rules_cache = None
    return load_rules(force=True)


def invalidate() -> None:
    global _rules_cache
    _rules_cache = None


def detect_high_risk(text: str, rules: dict | None = None) -> tuple[bool, list[str]]:
    """高危场景判定：命中即应转人工。"""
    active = rules or load_rules()
    kws = active.get("high_risk_handoff_keywords", [])
    hits = [k for k in kws if k and k in (text or "")]
    return bool(hits), hits


# ---------------------------------------------------------------- 数字核对

def _numbers(text: str) -> set[str]:
    t = normalize(text)
    out = {m.group(1) for m in _PRICE_RE.finditer(t)}
    for m in _UNIT_RE.finditer(t):
        unit = m.group(3)
        out.add(f"{m.group(1)}{unit}")
        if m.group(2):                       # 区间：两端都要算合法
            out.add(f"{m.group(2)}{unit}")
        # 同时记裸数字，容忍"最小 45"这类写法
        out.add(m.group(1))
        if m.group(2):
            out.add(m.group(2))
    return out


def _evidence_numbers(chunks: list[Chunk]) -> set[str]:
    ev = " ".join(c.text for c in chunks)
    return _numbers(ev)


def _strip_question(chunk: Chunk) -> str:
    """取答案正文，去掉 Q 行，避免把问题里的数字当成答案乱回。"""
    t = chunk.text
    if chunk.question and t.startswith(chunk.question):
        t = t[len(chunk.question):].strip()
    return t


def grounding(answer: str, chunks: list[Chunk]) -> float:
    """答案里的实词有多少能在证据中找到。

    仅核对数字是不够的：「质量问题我们承担运费」一个数字都没有，
    但在发货证据下完全没有依据。这一层挡的就是这种跨主题作答。
    """
    from .text import tokenize
    if not answer or not chunks:
        return 0.0
    a = set(tokenize(answer))
    if not a:
        return 1.0
    ev: set[str] = set()
    for c in chunks:
        ev |= set(tokenize(c.text))
    return len(a & ev) / len(a)


def _negated(text: str, start: int) -> bool:
    """命中位置前 8 字符内、最后一个标点之后是否出现否定词。

    只看同小句，避免"不支持退货。绝对不会"这种跨句误判成豁免。
    """
    prefix = text[max(0, start - 8):start]
    same_clause = re.split(r"[，。！？；,\.!?;]", prefix)[-1]
    return any(neg in same_clause for neg in NEGATION_PREFIXES)


def scan(text: str, rules: dict | None = None) -> dict:
    """合规扫描（不含证据核对）。人工改稿后、复制前都可单独调用。"""
    active = rules or load_rules()
    t = normalize(text)
    hits: list[dict] = []
    sanitized = text

    for item in active.get("overpromise_patterns", []):
        if not isinstance(item, dict):
            continue
        pattern = item.get("pattern")
        label = item.get("label") or "合规风险"
        strict = bool(item.get("strict", False))
        if not pattern:
            continue
        try:
            it = re.finditer(pattern, t, re.I)
        except re.error:
            continue
        for m in it:
            if not strict and _negated(t, m.start()):
                continue
            hits.append({"label": label, "matched": m.group(0),
                         "strict": strict})

    for hit in hits:
        if hit["matched"]:
            sanitized = sanitized.replace(hit["matched"],
                                          f"【需核实:{hit['matched']}】")

    return {"passed": not hits, "hits": hits, "sanitized_reply": sanitized}


def check(text: str, chunks: list[Chunk], strict: bool = True,
          min_grounding: float = GROUNDING_MIN,
          trusted_numbers: set[str] | None = None,
          rules: dict | None = None) -> GuardResult:
    """完整护栏：词库扫描 + 数字核对 + 证据覆盖度。

    trusted_numbers: 来自客户原话的数字（身高体重等）。
    这些数字合法性来自"客户自己说的"，不是来自知识库。
    不把它们排除掉，正确复述客户身高体重会被误判成编造。
    """
    t = normalize(text)
    violations: list[str] = []
    active = rules or load_rules()

    for item in active.get("overpromise_patterns", []):
        if not isinstance(item, dict):
            continue
        pattern = item.get("pattern")
        label = item.get("label") or "合规风险"
        is_strict = bool(item.get("strict", False))
        if not pattern:
            continue
        try:
            matches = list(re.finditer(pattern, t, re.I))
        except re.error:
            continue
        for m in matches:
            if not is_strict and _negated(t, m.start()):
                continue
            violations.append(f"{label}:{m.group(0)[:12]}")
            break

    unsupported: list[str] = []
    ev_nums = _evidence_numbers(chunks)
    trusted = trusted_numbers or set()
    for n in _numbers(text):
        if n in ev_nums or n in trusted:
            continue
        unsupported.append(n)
    if unsupported:
        violations.append("疑似编造数字:" + ",".join(sorted(unsupported)[:5]))

    g = grounding(text, chunks)
    if g < min_grounding:
        violations.append(f"证据支持不足(grounding={g:.2f})")

    if violations and strict:
        # 降级：只回证据原文，不加任何加工
        fallback = _strip_question(chunks[0]) if chunks else ""
        return GuardResult(ok=False, text=fallback, violations=violations,
                           unsupported=unsupported, grounding=g)
    return GuardResult(ok=True, text=text, violations=violations,
                       unsupported=unsupported, grounding=g)
