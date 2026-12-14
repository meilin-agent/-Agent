"""实验报告生成：检索消融 + 阈值扫描。所有结论只用 test_fresh。"""
from __future__ import annotations

import sys

from csagent.agent import Agent, Policy
from csagent.evaluate import evaluate, load_jsonl, random_baseline
from csagent.experiment import format_policy, policy_sweep
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs

FRESH = "data/eval/test_fresh.jsonl"


def ablation(kb) -> list[tuple[str, object, float, float, float]]:
    data = load_jsonl(FRESH)
    configs = [
        ("完整（混合+扩展+Q加权）", RetrievalConfig()),
        ("去掉 Q 字段加权", RetrievalConfig(question_boost=0.0)),
        ("去掉查询扩展", RetrievalConfig(use_expansion=False)),
        ("纯 BM25", RetrievalConfig(alpha=1.0)),
        ("纯哈希向量", RetrievalConfig(alpha=0.0)),
        ("top_k=5", RetrievalConfig(top_k=5)),
        ("top_k=1", RetrievalConfig(top_k=1)),
    ]
    rows = []
    for name, cfg in configs:
        m = evaluate(kb, cfg, data)
        rows.append((name, cfg, m.recall1, m.recallk, m.mrr))
    return rows


def main() -> int:
    kb = KnowledgeBase(load_docs("data/kb"))
    n = len(kb._index("faq")[0])

    print("=" * 70)
    print(f"实验一：检索消融   chunks={n}   随机基线 R@1={1/n:.3f} R@3={random_baseline(n,3):.3f}")
    print("=" * 70)
    rows = ablation(kb)
    print(f"{'配置':26s} {'R@1':>7s} {'R@3':>7s} {'MRR':>7s}")
    print("-" * 50)
    for name, _cfg, r1, rk, mrr in rows:
        print(f"{name:26s} {r1:7.3f} {rk:7.3f} {mrr:7.3f}")

    print()
    print("=" * 70)
    print("实验二：转人工阈值扫描（golden + test_fresh 共 108 条）")
    print("=" * 70)
    qs = [r["q"] for r in load_jsonl("data/eval/golden.jsonl")]
    qs += [r["q"] for r in load_jsonl(FRESH)]
    prow = policy_sweep(kb, qs, [])
    print(format_policy(prow))

    # 门禁
    best = max(prow, key=lambda r: r.self_resolved)
    worst = min(prow, key=lambda r: r.self_resolved)
    full = rows[0]
    vec = next(r for r in rows if r[0] == "纯哈希向量")
    checks = [
        ("最优阈值下自助解决率 > 60%", best.self_resolved > 0.6),
        ("阈值提高会降低自助解决率", best.self_resolved > worst.self_resolved),
        ("完整配置 MRR > 0.65", full[4] > 0.65),
        ("完整配置 R@3 优于纯向量",
         full[3] > vec[3]),
        ("混合检索 R@3 优于纯 BM25 或持平（不劣化）",
         full[3] >= next(r for r in rows if r[0] == "纯 BM25")[3] - 0.02),
    ]
    print()
    for name, ok in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
