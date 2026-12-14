"""中文文本处理：归一化、分词、相似度。纯标准库。

不用 jieba 的理由：
1. 这台机器 pip 装包会卡死；
2. 客服场景里未登录词极多（新品名、活动名、型号），词典分词反而更容易切错；
3. 单字 + bigram 对检索足够，且对未登录词更鲁棒。

代价：token 数变多，但知识库只有几十个 chunk，性能无影响。
"""
from __future__ import annotations

import re
import unicodedata

_CJK = r"\u4e00-\u9fff"
_CJK_RE = re.compile(f"[{_CJK}]")
_ALNUM_RE = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(rf"[^\w{_CJK}]+")

STOPWORDS = {
    "的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "是", "在", "有", "和", "就",
    "我", "你", "他", "她", "它", "这", "那", "个", "们", "请问", "问一下", "想问",
    "一下", "怎么", "怎样", "如何", "可以", "能不能", "能否", "是否", "麻烦", "谢谢",
    "你好", "您好", "亲", "宝贝", "客服", "在吗", "有人吗", "嘛", "呗", "啦",
}

# 口语 -> 规范说法。只做查询扩展（不替换原词），避免改写引入歧义。
SYNONYMS: dict[str, tuple[str, ...]] = {
    "多久": ("几天", "时效", "什么时候到"),
    "发货": ("出库", "寄出", "什么时候发", "发出"),
    "物流": ("快递", "单号", "到哪", "派送", "运输"),
    "退款": ("退钱", "返款", "钱什么时候退"),
    "退货": ("退掉", "退回去", "不想要了", "能退"),
    "换货": ("换一个", "换尺码", "换颜色", "换码"),
    "运费": ("邮费", "快递费", "包邮", "运险"),
    "优惠": ("打折", "满减", "便宜", "券", "折扣"),
    "尺码": ("尺寸", "大小", "码数", "码", "号"),
    "偏大": ("大一号", "宽松", "肥"),
    "偏小": ("小一号", "紧", "瘦"),
    "正品": ("真货", "假货", "是不是真的", "山寨"),
    "发票": ("开票", "票据", "增值税"),
    "无理由": ("7天无理由", "七天无理由", "无理由退换"),
    "破损": ("坏了", "裂了", "破了", "压坏"),
    "吊牌": ("标签", "挂牌", "防伪"),
    "材质": ("面料", "成分", "料子", "什么做的"),
    "缩水": ("变小", "洗了变小"),
    "掉色": ("褪色", "染色"),
    "库存": ("有货", "现货", "还有吗"),
    "定金": ("预售定金", "预付"),
    "尾款": ("补尾款", "付尾款"),
    "叠加": ("一起用", "同时用", "共用"),
    "单号": ("物流单号", "快递单号", "运单号", "查件"),
    "优先": ("加急", "先发", "尽快发", "优先发"),
    "款": ("款式", "型号", "颜色", "规格"),
    "收到": ("签收", "拿到", "到手"),
    "区间": ("范围", "尺码区间"),
}


def normalize(text: str) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text).lower()
    return _SPACE_RE.sub(" ", t).strip()


def strip_punct(text: str) -> str:
    return _PUNCT_RE.sub("", normalize(text))


def tokenize(text: str) -> list[str]:
    """CJK 单字 + bigram；ASCII 单词整取。用于 BM25 与向量。"""
    t = normalize(text)
    toks: list[str] = [m.group() for m in _ALNUM_RE.finditer(t)]
    cjk = "".join(_CJK_RE.findall(t))
    for ch in cjk:
        if ch not in STOPWORDS:
            toks.append(ch)
    for i in range(len(cjk) - 1):
        bg = cjk[i:i + 2]
        if bg not in STOPWORDS:
            toks.append(bg)
    return toks


# 功能字：置信度计算时剔除，它们不承载业务信息
FUNC_CHARS = set("我你您他她它们的了是吗呢吧啊呀哦嗯就都也还又很太更最"
                 "这那哪个些件张条只支双对份次回下上里外中"
                 "要想会能可可以请帮给说看觉得需应该一点儿些么什怎如何"
                 "在有和与或而且但所以因为如果就才刚已经过去来着把被让"
                 "一二三四五六七八九十百千万亿")


def content_chars(text: str) -> list[str]:
    """字符级内容表示，用于置信度。

    为什么不复用 tokenize：
    bigram 会跨越词边界产生噪声（"恤应""色恤"），
    这些词在知识库里必然不存在，当成 OOV 会给出满额惩罚，
    把正常的复杂问句误判成"知识库没有"。
    字符级没有这个缺陷，且对未登录词鲁棒。
    """
    t = normalize(text)
    out: list[str] = [m.group() for m in _ALNUM_RE.finditer(t)]
    out += [ch for ch in _CJK_RE.findall(t) if ch not in FUNC_CHARS]
    return out


def expand_query(query: str) -> str:
    t = normalize(query)
    extra: list[str] = []
    for key, vals in SYNONYMS.items():
        if key in t:
            extra.extend(vals)
    return query + (" " + " ".join(extra) if extra else "")


def cosine_norm(a: list[float], b: list[float]) -> float:
    """向量已 L2 归一化，点积即余弦。"""
    return sum(x * y for x, y in zip(a, b)) if a and b else 0.0


def truncate(text: str, n: int = 160) -> str:
    t = _SPACE_RE.sub(" ", text).strip()
    return t if len(t) <= n else t[: n - 1] + "…"
