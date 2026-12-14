"""知识库：加载、切块、检索。

两个关键设计决定（都是上一版踩坑后定的）：

1. 排序分与置信度信号必须分开。
   排序可以用逐查询归一化的分数（只要相对顺序对）；但置信度必须用
   跨查询可比的绝对量，否则"完全无关"和"高度相关"会被压成同一个值，
   阈值扫描就永远不动。

2. 切块策略可切换，因为这是要做的实验变量之一。
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Sequence

from .text import (content_chars, cosine_norm, expand_query, normalize,
                   tokenize)


# ---------------------------------------------------------------- 文档与切块

@dataclass
class Doc:
    doc_id: str
    title: str
    body: str
    category: str = "general"
    meta: dict[str, str] = field(default_factory=dict)


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    text: str
    category: str = "general"
    # 该 chunk 对应的"问题"部分，用于更精确的匹配
    question: str = ""


@dataclass
class Hit:
    chunk: Chunk
    score: float          # 排序分（可归一化，仅用于排序）
    lexical: float = 0.0
    vector: float = 0.0
    # ---- 以下为跨查询可比的绝对信号 ----
    coverage: float = 0.0     # 字符覆盖比例
    idf_coverage: float = 0.0 # idf 加权覆盖
    longest_run: int = 0      # query 与 chunk 的最长连续公共片段（字符数）
    semantic: float = 0.0     # 语义相似度（仅外部 embedder 时有值）

    @property
    def signal(self) -> float:
        """置信度用。不用 score，因为 score 是相对的。

        为什么还要乘 longest_run 因子：
        "明天会下雨吗" 里"天""下"都在知识库出现过，字符覆盖能到 0.5，
        但没有任何连续片段——这不叫匹配。真匹配天然带连续片段。
        """
        lexical = self.idf_coverage
        if self.longest_run < 2:
            lexical *= 0.35
        else:
            run_bonus = min(1.0, self.longest_run / 4.0)
            lexical *= (0.6 + 0.4 * run_bonus)

        if self.semantic > 0:
            # 语义与字面各占一半：语义能救"同义改写"，字面能挡"语义泛化过度"
            return 0.5 * lexical + 0.5 * self.semantic
        return lexical


def parse_front_matter(raw: str) -> tuple[dict[str, str], str]:
    """极简 front-matter，不引入 yaml。"""
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.split("\n")
    meta: dict[str, str] = {}
    end = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() in ("---", "..."):
            end = i
            break
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    if end is None:
        return {}, raw
    return meta, "\n".join(lines[end + 1:])


def load_docs(root: str) -> list[Doc]:
    docs: list[Doc] = []
    for dirpath, _dirs, files in os.walk(root):
        for fn in sorted(files):
            if not fn.endswith((".md", ".txt")):
                continue
            path = os.path.join(dirpath, fn)
            with open(path, encoding="utf-8") as f:
                meta, body = parse_front_matter(f.read())
            docs.append(Doc(
                doc_id=meta.get("id") or os.path.splitext(fn)[0],
                title=meta.get("title") or fn,
                body=body.strip(),
                category=meta.get("category", "general"),
                meta=meta,
            ))
    return docs


def load_docs_all(primary: str = "data/kb",
                  extra: str = "data/kb_imported") -> list[Doc]:
    """加载主知识库 + 导入的知识库。

    分成两个目录是为了区分"手写维护"和"资料导入"，
    方便单独更新、回滚。
    """
    docs = load_docs(primary) if os.path.isdir(primary) else []
    if os.path.isdir(extra):
        docs += load_docs(extra)
    return docs


_QA_RE = re.compile(r"^(?:#{2,4}\s*)?(?:Q|问)\s*[:：]\s*(.+)$", re.M)
_ANS_RE = re.compile(r"^(?:#{2,4}\s*)?(?:A|答)\s*[:：]\s*", re.M)


def chunk_doc(doc: Doc, strategy: str = "faq") -> list[Chunk]:
    """faq: 按 Q/A 成对切（推荐）；paragraph: 按空行切；line: 按行切。"""
    chunks: list[Chunk] = []

    if strategy == "faq":
        # 找出所有 Q 的位置，答案从该 Q 之后到下一个 Q 之前
        marks = list(_QA_RE.finditer(doc.body))
        if not marks:
            return [Chunk(f"{doc.doc_id}#0", doc.doc_id, doc.title,
                          doc.body, doc.category)]
        for i, m in enumerate(marks):
            start = m.end()
            end = marks[i + 1].start() if i + 1 < len(marks) else len(doc.body)
            segment = doc.body[start:end]
            ans = _ANS_RE.sub("", segment).strip()
            question = m.group(1).strip()
            text = f"{question} {ans}".strip()
            if text:
                chunks.append(Chunk(f"{doc.doc_id}#{i}", doc.doc_id, doc.title,
                                    text, doc.category, question=question))
        return chunks

    if strategy == "paragraph":
        parts = [p.strip() for p in re.split(r"\n\s*\n", doc.body) if p.strip()]
    elif strategy == "line":
        parts = [p.strip() for p in doc.body.split("\n") if p.strip()]
    else:
        raise ValueError(f"unknown strategy: {strategy}")

    for i, p in enumerate(parts):
        chunks.append(Chunk(f"{doc.doc_id}#{i}", doc.doc_id, doc.title,
                            p, doc.category))
    return chunks


# ---------------------------------------------------------------- 检索

class BM25:
    def __init__(self, docs_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(t) for t in docs_tokens]
        self.lens = [len(t) for t in docs_tokens]
        self.n = len(docs_tokens)
        self.avgdl = (sum(self.lens) / self.n) if self.n else 0.0
        df = Counter()
        for t in docs_tokens:
            for w in set(t):
                df[w] += 1
        self.idf = {w: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.tokens = [set(t) for t in docs_tokens]

    def score(self, qtokens: Sequence[str]) -> list[float]:
        out = []
        for i in range(self.n):
            tf, dl = self.tfs[i], self.lens[i] or 1
            s = 0.0
            for w in qtokens:
                f = tf.get(w, 0)
                if not f:
                    continue
                idf = self.idf.get(w, 0.0)
                s += idf * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            out.append(s)
        return out


def _longest_common_substring(a: str, b: str) -> int:
    """最长公共连续子串长度。用于判定"是否有真实片段重合"。"""
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def _blend(base: float, signal: float, w: float) -> float:
    """把归一化排序分与字符覆盖融合。两者都已在 [0,1]。"""
    return (1 - w) * base + w * signal


class HashingVectorizer:
    """确定性 hashing 词袋。不依赖外部模型，可离线复现。

    注意：这不是语义向量。它的作用只是提供"词形不同但成分相近"的补充召回，
    真实语义检索需要接 embedding API。这一点必须在报告里讲清楚。
    """

    def __init__(self, dim: int = 512):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _bucket(self, token: str) -> int:
        # 用 FNV-1a 而不是内置 hash：后者每个进程随机化，索引无法复现
        h = 0x811C9DC5
        for byte in token.encode("utf-8"):
            h ^= byte
            h = (h * 0x01000193) & 0xFFFFFFFF
        return h % self.dim

    def transform(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for t in tokenize(text):
            v[self._bucket(t)] += 1.0
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v] if n else v


@dataclass
class RetrievalConfig:
    strategy: str = "faq"
    top_k: int = 3
    alpha: float = 0.5          # 1.0=纯 BM25，0.0=纯向量
    use_expansion: bool = True
    # 扩展词的权重。必须显著小于 1：实测 1.0 时同义词会盖过原词，
    # "多久发货" 会被 "现在下单什么时候能收到" 抢走。
    expansion_weight: float = 0.25
    # 问题字段的额外权重：用户提问的句式和 Q 更接近
    question_boost: float = 0.6
    # 排序里字符覆盖所占比重。设为 0 会退回"排序与置信度脱节"的旧行为。
    signal_weight: float = 0.45

    def key(self) -> str:
        return (f"{self.strategy}|k={self.top_k}|a={self.alpha:.2f}"
                f"|exp={int(self.use_expansion)}")


class KnowledgeBase:
    def __init__(self, docs: Sequence[Doc], dim: int = 512, embedder=None):
        self.docs = list(docs)
        # embedder 可插拔：
        #   None           -> 哈希词袋（离线、无依赖、无语义）
        #   OllamaEmbedder -> 本地 bge-m3（真语义，需 Ollama 运行）
        #   APIEmbedder    -> 云端向量服务
        self.embedder = embedder
        self._external_embed = embedder is not None
        self.vectorizer = HashingVectorizer(dim)
        self._cache: dict[str, tuple[list[Chunk], BM25, list[list[float]]]] = {}

    def _index(self, strategy: str):
        if strategy in self._cache:
            return self._cache[strategy]
        chunks: list[Chunk] = []
        for d in self.docs:
            chunks.extend(chunk_doc(d, strategy))
        if not chunks:
            raise ValueError("knowledge base is empty")
        # 索引时把问题部分加权：用户提问和 Q 的相似度比和 A 的更高
        bodies = [c.question + " " + c.text if c.question else c.text for c in chunks]
        bm25 = BM25([tokenize(b) for b in bodies])
        if self._external_embed:
            vecs = self.embedder.embed_batch(bodies)
        else:
            vecs = [self.vectorizer.transform(b) for b in bodies]
        # 问题字段单独建一个 BM25，用于加权
        q_bm25 = BM25([tokenize(c.question) if c.question else [] for c in chunks])
        # 字符级 idf：只用于置信度，不受 bigram 噪声影响
        char_tokens = [content_chars(c.question + " " + c.text) for c in chunks]
        char_idf: dict[str, float] = {}
        n = len(chunks)
        df: dict[str, int] = {}
        for toks in char_tokens:
            for w in set(toks):
                df[w] = df.get(w, 0) + 1
        for w, c in df.items():
            char_idf[w] = math.log(1 + (n - c + 0.5) / (c + 0.5))
        char_sets = [set(t) for t in char_tokens]
        char_texts = ["".join(content_chars(c.question + " " + c.text)) for c in chunks]
        max_idf = max(char_idf.values()) if char_idf else 1.0
        self._cache[strategy] = (chunks, bm25, vecs, q_bm25,
                                 char_sets, char_idf, max_idf, n, char_texts)
        return self._cache[strategy]

    def search(self, query: str, cfg: RetrievalConfig) -> list[Hit]:
        (chunks, bm25, vecs, q_bm25,
         char_sets, char_idf, char_max_idf, n_chunks, char_texts) = self._index(cfg.strategy)
        # 排序用扩展后的查询（提高召回）；
        # 但置信度必须只用原始查询的词——扩展进来的是同义词，
        # 如果算进分母，正常问题会因为"同义词没出现在文档里"被无端扣分。
        raw_q = normalize(query)
        raw_qset = set(tokenize(raw_q)) or set(tokenize(query))
        extra_tokens: list[str] = []
        if cfg.use_expansion:
            expanded = expand_query(query)
            extra_tokens = [t for t in tokenize(expanded) if t not in raw_qset]

        # 原词与扩展词分开打分再加权，避免同义词喧宾夺主
        lex_raw = bm25.score(list(raw_qset))
        if cfg.question_boost > 0:
            q_lex = q_bm25.score(list(raw_qset))
            lex_raw = [a + cfg.question_boost * b for a, b in zip(lex_raw, q_lex)]
        if extra_tokens:
            w = cfg.expansion_weight
            lex_extra = bm25.score(extra_tokens)
            lex_raw = [a + w * b for a, b in zip(lex_raw, lex_extra)]
        # 语义向量用纯原始查询：查询扩展是给关键词召回用的，
        # 拼进向量会稀释语义，实测会让余弦虚高到饱和
        if self._external_embed:
            qv = self.embedder.embed(raw_q)
        else:
            qtext = raw_q + " " + expand_query(query) if cfg.use_expansion else raw_q
            qv = self.vectorizer.transform(qtext)
        vec_raw = [cosine_norm(qv, v) for v in vecs]

        # 归一化仅用于融合排序，不用于置信度
        def mm(xs: list[float]) -> list[float]:
            lo, hi = min(xs), max(xs)
            if hi - lo < 1e-12:
                return [0.0] * len(xs)
            return [(x - lo) / (hi - lo) for x in xs]

        lex_n, vec_n = mm(lex_raw), mm(vec_raw)

        # 绝对信号：字符级 idf 加权覆盖。
        # 两个关键点：
        # 1) 用字符级而非 bigram：避免"恤应""色恤"这类跨词噪声被判成 OOV；
        # 2) OOV 词计入分母并给满惩罚，否则"你们老板是谁"会因为实词全 OOV
        #    而被判成 1.0。
        qchars = content_chars(raw_q) or list(raw_qset)
        qchar_set = set(qchars)
        weight = {w: char_idf.get(w, char_max_idf) for w in qchar_set}
        idf_sum = sum(weight.values()) or 1.0
        qchar_seq = "".join(qchars)
        hits: list[Hit] = []
        for i, c in enumerate(chunks):
            matched = qchar_set & char_sets[i]
            cov = len(matched) / len(qchar_set) if qchar_set else 0.0
            idf_cov = sum(weight[w] for w in matched) / idf_sum
            run = _longest_common_substring(qchar_seq, char_texts[i])
            base = cfg.alpha * lex_n[i] + (1 - cfg.alpha) * vec_n[i]
            # 排序必须和置信度用同一个信号，否则会出现
            # "排第一的 chunk 置信度 0.11，排第二的有 0.46" 这种矛盾
            hits.append(Hit(
                chunk=c,
                score=_blend(base, idf_cov, cfg.signal_weight),
                lexical=lex_n[i], vector=vec_n[i],
                coverage=cov, idf_coverage=idf_cov, longest_run=run,
                # 实测 bge-m3 余弦分布：
                #   相关查询 top1 ≈ 0.65~0.79
                #   无关查询 top1 ≈ 0.46~0.49
                # 所以用 0.45~0.80 做线性映射，能有效区分
                semantic=(max(0.0, min(1.0, (vec_raw[i] - 0.45) / 0.35))
                          if self._external_embed else 0.0),
            ))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[: cfg.top_k]

    def doc_body(self, doc_id: str) -> str:
        for d in self.docs:
            if d.doc_id == doc_id:
                return d.body
        return ""

    def doc_with_pattern(self, pattern: str) -> tuple[str, str]:
        """找第一篇匹配正则的文档，返回 (doc_id, body)。

        尺码表这类结构化信息常被切块拆散，检索命中的 chunk 未必包含表格，
        因此需要按内容去找"真正载有表格的那篇文档"。
        """
        import re as _re
        for d in self.docs:
            if _re.search(pattern, d.body):
                return d.doc_id, d.body
        return "", ""

    def stats(self) -> dict:
        return {"docs": len(self.docs),
                "chunks_by_strategy": {
                    s: len(self._index(s)[0]) for s in ("faq", "paragraph", "line")}}
