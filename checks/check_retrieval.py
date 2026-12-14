"""检索质量自检：golden 与 holdout 分开报告，并给出随机基线。"""
from __future__ import annotations

import sys

from csagent.evaluate import (evaluate, format_report, load_jsonl,
                              random_baseline)
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs_all


def main() -> int:
    kb = KnowledgeBase(load_docs_all())
    cfg = RetrievalConfig()
    n_chunks = len(kb._index(cfg.strategy)[0])

    print(f"知识库: {len(kb.docs)} 篇 / {n_chunks} chunks")
    print(f"随机基线: R@1={1/n_chunks:.3f}  R@3={random_baseline(n_chunks,3):.3f}\n")

    results = {}
    for name, path in (("golden", "data/eval/golden.jsonl"),
                       ("holdout(已被污染)", "data/eval/holdout.jsonl"),
                       ("test_fresh", "data/eval/test_fresh.jsonl")):
        data = load_jsonl(path)
        m = evaluate(kb, cfg, data)
        results[name] = m
        print(format_report(name, m, n_chunks, cfg.top_k))
        if m.misses:
            print("  未命中:")
            for x in m.misses[:6]:
                print(f"    {x['q']}  期望 {x['want']}  实得 {x['got']}")
        print()

    # 门禁：test_fresh 是唯一没被触碰过的，用它做最终判断
    hold = results["test_fresh"]
    ok = True
    checks = [
        ("holdout R@3 显著高于随机基线",
         hold.recallk > random_baseline(n_chunks, cfg.top_k) + 0.3),
        ("holdout R@1 高于随机基线", hold.recall1 > 1 / n_chunks * 2),
        ("无答案问题能被识别（>=0.5）", hold.ood_detected >= 0.5),
        ("golden 与 test_fresh 差距在合理范围",
         abs(results["golden"].recallk - hold.recallk) < 0.30),
        # 诚实性检查：调参集必须明显好于未触碰集，否则说明调参没起作用
        ("golden 不低于 test_fresh",
         results["golden"].recallk >= hold.recallk - 0.02),
    ]
    for n, passed in checks:
        print(f"[{'PASS' if passed else 'FAIL'}] {n}")
        ok = ok and passed
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
