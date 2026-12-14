"""商品自动识别。

为什么需要这一层（移植后新增的能力）：
原来商品信息只能以 markdown 段落塞进知识库，结果是
- 无法结构化查询/编辑，商家改个价格要重写整篇文档；
- 买家问"这件多少钱"时，系统不知道"这件"是哪件。

商品本身存在 store.py 的 products / size_charts 两张表里，
本模块只负责一件事：**从买家消息判断他在问哪个商品**。

识别策略刻意保守（宁可识别不出，也不绑定错）：
- 商品 ID 必须完整边界命中，`PDD_9921` 不能命中 `PDD_99210`；
- 名称用"最长公共连续片段优先，bigram 覆盖率兜底"；
- 多个商品得分接近时判定歧义，**不绑定**，交人工选择。
  绑定错的代价是答错商品参数，比不绑定严重得多。

刻意不做的事：不从知识库正文里抽尺码表。那件事由 slots.parse_size_table
负责（它已有完整的区间推理），这里再实现一遍就是重复实现 + 两套口径。
"""
from __future__ import annotations

import re
from typing import Any

AMBIGUOUS_PRODUCT = "消息提到多个商品或得分接近，请人工确认咨询商品"

# 用便宜的预筛快速跳过不可能匹配的商品名
_MIN_NAME_LEN = 2


def products_mentioned_by_id(text: str,
                             products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """找出消息里出现的完整商品 ID。

    边界判定是必需的：买家发 `PDD_9921` 时，不能用子串命中 `PDD_99210`，
    否则会把 A 商品的参数答给 B 商品。
    """
    out = []
    low = (text or "").casefold()
    if not low:
        return out
    for p in products:
        pid = str(p.get("product_id") or "").strip().casefold()
        if not pid:
            continue
        pattern = rf"(?<![a-z0-9_\-])(?<![a-z0-9]\.){re.escape(pid)}(?![a-z0-9_\-]|\.[a-z0-9])"
        if re.search(pattern, low):
            out.append(p)
    return out


def _normalize(text: str) -> str:
    """去掉空白/标点/下划线后比较，避免"纯棉-T恤（白）"与"纯棉T恤白"不等。"""
    return re.sub(r"[\s\W_]+", "", str(text or "").lower(), flags=re.UNICODE)


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _longest_common_length(left: str, right: str) -> int:
    if not left or not right:
        return 0
    prev = [0] * (len(right) + 1)
    best = 0
    for lc in left:
        cur = [0] * (len(right) + 1)
        for j, rc in enumerate(right, start=1):
            if lc == rc:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def resolve_product_match(
    message: str, products: list[dict[str, Any]], min_score: float = 0.35,
) -> tuple[dict[str, Any] | None, bool]:
    """返回 (命中的商品, 是否歧义)。

    歧义时不返回商品 —— 调用方应转人工，而不是猜一个。
    """
    raw = str(message or "").strip()
    if not raw or not products:
        return None, False
    norm_msg = _normalize(raw)
    if not norm_msg:
        return None, False

    mentioned = products_mentioned_by_id(raw, products)
    if len(mentioned) > 1:
        return None, True
    if mentioned:
        p = mentioned[0]
        return {"product_id": p["product_id"], "name": p.get("name") or "",
                "score": 1.0, "reason": "商品ID命中"}, False

    msg_grams = _bigrams(norm_msg)
    scored: list[tuple[float, dict[str, Any], str]] = []
    for p in products:
        norm_name = _normalize(p.get("name") or "")
        if not p.get("product_id") or len(norm_name) < _MIN_NAME_LEN:
            continue

        score = 0.0
        reason = ""
        common = _longest_common_length(norm_msg, norm_name)
        if common >= 6:
            score = min(0.72 + common * 0.02, 0.96)
            reason = f"名称连续匹配 {common} 字"
        else:
            overlap = _bigrams(norm_name) & msg_grams
            if overlap:
                coverage = len(overlap) / max(len(_bigrams(norm_name)), 1)
                score = min(0.3 + 0.85 * coverage, 0.9)
                reason = f"名称片段命中 {len(overlap)} 处"

        for sku in p.get("skus") or []:
            norm_sku = _normalize(sku)
            if len(norm_sku) >= 4 and norm_sku in norm_msg:
                if score < 0.8:
                    score = 0.8
                    reason = "SKU 命中"
                break

        if score > 0:
            scored.append((score, p, reason))

    if not scored:
        return None, False

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best_product, best_reason = scored[0]
    if best_score < min_score:
        return None, False

    if len(scored) > 1:
        second = scored[1][0]
        # 两档阈值：分数不高时，差距再大也不够可信；
        # 分数很高时，也要有足够领先度，否则说明两个商品名字太像。
        if best_score < 0.85 and best_score - second < 0.06:
            return None, True
        if best_score < 0.99 and best_score - second < 0.03:
            return None, True

    return {"product_id": best_product["product_id"],
            "name": best_product.get("name") or "",
            "score": round(float(best_score), 3),
            "reason": best_reason}, False


def match_product(message: str, products: list[dict[str, Any]],
                  min_score: float = 0.35) -> dict[str, Any] | None:
    """只要结果不关心歧义的便捷入口。"""
    match, _ambiguous = resolve_product_match(message, products, min_score)
    return match
