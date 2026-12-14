"""检索质量评估。

必须报告随机基线：知识库只有 32 个 chunk、top_k=3，
随机命中率约为 1-(29/32)(28/31)(27/30) ≈ 24%。不报基线的 R@3 没有意义。
"""
from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass

from .kb import KnowledgeBase, RetrievalConfig


def load_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@dataclass
class RetrievalMetrics:
    n: int = 0
    n_answerable: int = 0
    recall1: float = 0.0
    recallk: float = 0.0
    mrr: float = 0.0
    # 拒答能力：无答案问题是否被低置信度识别出来
    ood_n: int = 0
    ood_detected: float = 0.0
    misses: list[dict] = None

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "misses"}
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def random_baseline(n_chunks: int, k: int = 3, trials: int = 2000) -> float:
    """随机 top-k 命中率，作为最低参考线。"""
    if n_chunks <= 0:
        return 0.0
    miss = 1.0
    for i in range(min(k, n_chunks)):
        miss *= (n_chunks - 1 - i) / (n_chunks - i)
    return 1 - miss


def evaluate(kb: KnowledgeBase, cfg: RetrievalConfig, data: list[dict],
             ood_threshold: float = 0.25) -> RetrievalMetrics:
    m = RetrievalMetrics(misses=[])
    rr = 0.0
    hit1 = hitk = 0
    for row in data:
        m.n += 1
        hits = kb.search(row["q"], cfg)
        want = row.get("chunk")
        if want is None:
            m.ood_n += 1
            if hits and hits[0].signal < ood_threshold:
                m.ood_detected += 1
            continue
        m.n_answerable += 1
        ids = [h.chunk.chunk_id for h in hits]
        if want in ids:
            rank = ids.index(want) + 1
            rr += 1.0 / rank
            hitk += 1
            if rank == 1:
                hit1 += 1
        else:
            m.misses.append({"q": row["q"], "want": want, "got": ids,
                             "top_signal": round(hits[0].signal, 3) if hits else 0.0})
    n = m.n_answerable or 1
    m.recall1 = hit1 / n
    m.recallk = hitk / n
    m.mrr = rr / n
    if m.ood_n:
        m.ood_detected /= m.ood_n
    return m


def format_report(name: str, m: RetrievalMetrics, n_chunks: int, k: int) -> str:
    base_r1 = 1 / n_chunks if n_chunks else 0
    base_rk = random_baseline(n_chunks, k)
    lines = [
        f"[{name}] n={m.n} (可答 {m.n_answerable} / 无答案 {m.ood_n})",
        f"  R@1     = {m.recall1:.3f}   (随机基线 {base_r1:.3f})",
        f"  R@{k}     = {m.recallk:.3f}   (随机基线 {base_rk:.3f})",
        f"  MRR     = {m.mrr:.3f}",
        f"  拒答识别 = {m.ood_detected:.3f}  (无答案问题中置信度低于阈值的比例)",
    ]
    return "\n".join(lines)
