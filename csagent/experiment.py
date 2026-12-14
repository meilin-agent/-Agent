"""实验：RAG 参数对比 + 转人工阈值扫描。

必须同时报告：
1. 随机基线（否则检索指标没有意义）
2. holdout 指标（golden 上的是过拟合值）
3. 转人工率与自助解决率的权衡曲线（不能只看单一指标）
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace

from .agent import Agent, Policy
from .evaluate import evaluate, load_jsonl, random_baseline
from .kb import KnowledgeBase, RetrievalConfig, load_docs

GOLDEN = "data/eval/golden.jsonl"
HOLDOUT = "data/eval/holdout.jsonl"


@dataclass
class SweepRow:
    config: str
    strategy: str
    top_k: int
    alpha: float
    expansion: bool
    golden_r1: float
    holdout_r1: float
    holdout_r3: float
    holdout_mrr: float
    ood_detect: float


def retrieval_sweep(kb: KnowledgeBase) -> list[SweepRow]:
    golden, holdout = load_jsonl(GOLDEN), load_jsonl(HOLDOUT)
    rows: list[SweepRow] = []
    for strategy in ("faq", "paragraph", "line"):
        for top_k in (1, 3, 5):
            for alpha in (0.0, 0.5, 1.0):
                for exp in (True, False):
                    cfg = RetrievalConfig(strategy=strategy, top_k=top_k,
                                          alpha=alpha, use_expansion=exp)
                    mg = evaluate(kb, cfg, golden)
                    mh = evaluate(kb, cfg, holdout)
                    rows.append(SweepRow(cfg.key(), strategy, top_k, alpha, exp,
                                         mg.recall1, mh.recall1, mh.recallk,
                                         mh.mrr, mh.ood_detected))
    rows.sort(key=lambda r: (-r.holdout_mrr, -r.holdout_r3))
    return rows


@dataclass
class PolicyRow:
    min_signal: float
    min_confidence: float
    handoff_rate: float
    self_resolved: float
    avg_conf: float
    answered: int
    total: int


def policy_sweep(kb: KnowledgeBase, questions: list[str],
                 signals: list[float]) -> list[PolicyRow]:
    """扫描转人工阈值，观察 转人工率 与 自助解决率 的权衡。

    用同一批问题，只改阈值——这样差异完全来自策略，不来自样本。
    """
    rows: list[PolicyRow] = []
    for min_sig in (0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50):
        for min_conf in (0.30, 0.45, 0.60, 0.75):
            agent = Agent(kb, RetrievalConfig(), Policy(min_signal=min_sig,
                                                        min_confidence=min_conf))
            handoff = 0
            confs = []
            for q in questions:
                r = agent.reply(q)
                confs.append(r.confidence)
                if r.handoff:
                    handoff += 1
            n = len(questions)
            rows.append(PolicyRow(
                min_signal=min_sig, min_confidence=min_conf,
                handoff_rate=handoff / n,
                self_resolved=(n - handoff) / n,
                avg_conf=sum(confs) / n,
                answered=n - handoff, total=n))
    return rows


def format_sweep(rows: list[SweepRow], n_chunks: int) -> str:
    base = random_baseline(n_chunks, 3)
    lines = [f"chunks={n_chunks}  随机基线 R@1={1/n_chunks:.3f} R@3={base:.3f}",
             f"{'配置':38s} {'gold-R@1':>9s} {'hold-R@1':>9s} {'hold-R@3':>9s} {'MRR':>7s} {'拒答':>6s}",
             "-" * 84]
    for r in rows[:15]:
        lines.append(f"{r.config:38s} {r.golden_r1:9.3f} {r.holdout_r1:9.3f} "
                     f"{r.holdout_r3:9.3f} {r.holdout_mrr:7.3f} {r.ood_detect:6.3f}")
    return "\n".join(lines)


def format_policy(rows: list[PolicyRow]) -> str:
    lines = [f"{'min_signal':>10s} {'min_conf':>9s} {'转人工率':>9s} {'自助解决':>9s} {'平均置信':>9s}",
             "-" * 52]
    for r in rows:
        lines.append(f"{r.min_signal:10.2f} {r.min_confidence:9.2f} "
                     f"{r.handoff_rate:9.2%} {r.self_resolved:9.2%} {r.avg_conf:9.3f}")
    return "\n".join(lines)
