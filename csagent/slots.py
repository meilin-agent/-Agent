"""槽位适配：把知识库里的通用答案，按当前客户的实际槽位重新作答。

为什么必须有这一层：
知识库里写的是"165cm 50kg 处于 M 码下限，宽松建议 L 码"。
客户若是 165cm/55kg，直接照搬这句话就是错的——数字对不上。
这一类错误在客服场景里非常致命（尺码答错直接导致退货）。

策略：不从答案里抠数字再替换（那样极易出错），
而是把知识库里的规则表解析成结构化数据，再用客户的槽位重新推理。
规则找不到时，宁可转人工，也不输出"看起来对"的答案。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class SizeRow:
    code: str
    height_min: float | None = None
    height_max: float | None = None
    weight_min: float | None = None
    weight_max: float | None = None


@dataclass
class SlotAdvice:
    """槽位推理结果。"""
    handled: bool
    text: str = ""
    reason: str = ""
    used_slots: dict = field(default_factory=dict)


# 尺码表：S 码适合 155-160cm / 45-50kg
_SIZE_RE = re.compile(
    r"([SMLX]{1,3})\s*码[^0-9]{0,8}"
    r"(\d{2,3})\s*[-~到]\s*(\d{2,3})\s*cm\s*/\s*"
    r"(\d{2,3})\s*[-~到]\s*(\d{2,3})\s*kg", re.I)


def parse_size_table(text: str) -> list[SizeRow]:
    rows: list[SizeRow] = []
    for m in _SIZE_RE.finditer(text):
        rows.append(SizeRow(
            code=m.group(1).upper(),
            height_min=float(m.group(2)), height_max=float(m.group(3)),
            weight_min=float(m.group(4)), weight_max=float(m.group(5)),
        ))
    return rows


def _row_hit(row: SizeRow, h: float | None, w: float | None) -> bool:
    ok = True
    if h is not None and row.height_min is not None:
        ok = ok and row.height_min <= h <= row.height_max
    if w is not None and row.weight_min is not None:
        ok = ok and row.weight_min <= w <= row.weight_max
    return ok


def advise_size(slots: dict, evidence_text: str, prefer_loose: bool) -> SlotAdvice:
    """按客户实际身高体重在尺码表里定位，并给出选码建议。

    prefer_loose 来自客户原话（"宽松""大一点""修身""紧"）。
    """
    h = slots.get("height_cm")
    w = slots.get("weight")
    if h is None and w is None:
        return SlotAdvice(False, reason="no_body_slots")

    rows = parse_size_table(evidence_text)
    if not rows:
        return SlotAdvice(False, reason="no_size_table_in_evidence")

    hits = [r for r in rows if _row_hit(r, h, w)]
    used = {"height_cm": h, "weight": w, "prefer_loose": prefer_loose}

    if not hits:
        # 体重超表：只按身高给建议会误导（200kg 和 60kg 是两回事）
        wmin = min((r.weight_min for r in rows if r.weight_min is not None), default=None)
        wmax = max((r.weight_max for r in rows if r.weight_max is not None), default=None)
        if w is not None and wmax is not None and w > wmax:
            return SlotAdvice(True,
                f"您体重 {w:g}kg 已超出本款尺码表上限（最大 {wmax:g}kg），"
                f"本款版型可能不合适。建议联系客服确认是否有更大码，或看看店内宽松款。",
                used_slots=used)
        if w is not None and wmin is not None and w < wmin:
            return SlotAdvice(True,
                f"您体重 {w:g}kg 低于本款尺码表下限（最小 {wmin:g}kg），"
                f"最小 {rows[0].code} 码可能偏大，建议结合胸围确认。",
                used_slots=used)

        # 落在表外：给出最近的边界建议
        if h is not None:
            below = [r for r in rows if r.height_max is not None and h < r.height_min]
            above = [r for r in rows if r.height_min is not None and h > r.height_max]
            if below:
                r = min(below, key=lambda x: x.height_min)
                return SlotAdvice(True,
                    f"按您 {h:g}cm 的身高，本款 {r.code} 码是偏小的，建议至少 {r.code} 码，"
                    f"具体可参考详情页尺码表。", used_slots=used)
            if above:
                r = max(above, key=lambda x: x.height_max)
                return SlotAdvice(True,
                    f"按您 {h:g}cm 的身高，本款最大 {r.code} 码，可能偏小，"
                    f"建议联系客服确认是否有更大码。", used_slots=used)
        return SlotAdvice(False, reason="body_slots_out_of_table")

    # 命中区间。若同时命中两个（区间边界重叠），按宽松偏好取大一码
    codes = [r.code for r in rows]
    if len(hits) == 1:
        r = hits[0]
        chosen = r.code
        if prefer_loose:
            i = codes.index(r.code)
            if i + 1 < len(codes):
                chosen = codes[i + 1]
    else:
        # 落在两码交界
        idxs = sorted(codes.index(r.code) for r in hits)
        chosen = codes[idxs[0]] if not prefer_loose else codes[idxs[-1]]

    idx = codes.index(chosen)
    nxt = codes[idx + 1] if idx + 1 < len(codes) else None
    prv = codes[idx - 1] if idx > 0 else None

    bits = []
    if h is not None and w is not None:
        bits.append(f"您身高 {h:g}cm、体重 {w:g}kg")
    elif h is not None:
        bits.append(f"您身高 {h:g}cm")
    else:
        bits.append(f"您体重 {w:g}kg")

    text = "，".join(bits) + f"，建议选 {chosen} 码。"
    if prefer_loose:
        text += "您想要宽松效果，这个码是合适的。"
    if nxt:
        text += f"如果喜欢更宽松可以选 {nxt} 码。"
    elif prv:
        text += f"如果喜欢修身可以选 {prv} 码。"
    text += "具体请以详情页尺码表为准。"
    return SlotAdvice(True, text, used_slots=used)


# 客户原话里的版型偏好
_LOOSE_PAT = re.compile(r"宽松|大一点|大一号|松一点|肥大|oversize", re.I)
_TIGHT_PAT = re.compile(r"修身|紧一点|贴身|显瘦|小一点|小一号", re.I)


def detect_preference(text: str) -> bool:
    """返回 True 表示偏好宽松。修身偏好也返回 False（走默认码）。"""
    return bool(_LOOSE_PAT.search(text or ""))
