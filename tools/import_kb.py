"""知识库导入：把任意资料丢进 data/inbox，自动转成知识库条目。

支持：.txt .md .docx .csv（PDF 需另装库）
流程：
  原文 -> LLM 抽取 Q/A 对 -> 写成 data/kb_imported/*.md -> 自动进入检索

用法：
    python tools/import_kb.py                    # 处理 inbox 里所有文件
    python tools/import_kb.py --file 价格表.docx  # 处理单个文件
    python tools/import_kb.py --raw              # 不调 LLM，整篇作为一条知识
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from csagent.llm import LLMClient

INBOX = "data/inbox"
OUT = "data/kb_imported"

EXTRACT_PROMPT = """你是电商客服知识库整理助手。

从下面的资料中抽取「顾客可能问的问题 + 标准答复」，整理成问答对。

【要求】
1. 每个问题必须是顾客会真实问出口的口语化短句（例如"多久发货""能退吗"）
2. 答案必须**完全来自资料原文**，不要补充、不要推测、不要润色
3. 一个问题可以有多个问法，用 | 分隔
4. 资料里没有的信息，不要编造
5. 只输出 JSON 数组，不要任何解释或 Markdown 代码块

【输出格式】
[
  {"q": "多久发货|几天能发", "a": "现货48小时内发出"},
  {"q": "包邮吗", "a": "满99元包邮"}
]

【资料原文】
"""


def read_file(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".md"):
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext == ".docx":
        try:
            import docx
            d = docx.Document(path)
            parts = [p.text for p in d.paragraphs if p.text.strip()]
            for t in d.tables:
                for row in t.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            return "\n".join(parts)
        except ImportError:
            raise RuntimeError("需要 python-docx：pip install python-docx")
    if ext == ".csv":
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext == ".pdf":
        raise RuntimeError("PDF 需要额外库：pip install pypdf")
    raise RuntimeError(f"不支持的文件类型: {ext}")


def parse_qa(raw: str) -> list[dict] | None:
    """解析 LLM 返回的 JSON，容忍常见的格式偏差。"""
    t = raw.strip()
    if t.startswith("```"):
        t = re.sub(r"^```\w*\n?", "", t)
        t = re.sub(r"\n?```$", "", t)
    # 找到第一个 [ 和最后一个 ]
    i, j = t.find("["), t.rfind("]")
    if i == -1 or j == -1:
        return None
    try:
        data = json.loads(t[i:j + 1])
    except Exception:
        return None
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        q = str(item.get("q") or item.get("question") or "").strip()
        a = str(item.get("a") or item.get("answer") or "").strip()
        if q and a:
            out.append({"q": q, "a": a})
    return out or None


def make_md(title: str, pairs: list[dict], source: str) -> str:
    cat = guess_category(f"{title} " + " ".join(p["q"] + p["a"] for p in pairs))
    doc_id = "imp-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:10]
    lines = ["---", f"id: {doc_id}", f"title: {title}", f"category: {cat}",
             f"source: {source}", "---", ""]
    for p in pairs:
        lines.append(f"Q: {p['q']}")
        lines.append(f"A: {p['a']}")
        lines.append("")
    return "\n".join(lines)


def guess_category(text: str) -> str:
    rules = [
        ("logistics", ("发货", "快递", "物流", "运费", "包邮", "到货")),
        ("after_sales", ("退", "换", "退款", "售后", "破损", "发票")),
        ("promotion", ("优惠", "满减", "券", "活动", "折", "价")),
        ("product", ("材质", "面料", "尺码", "颜色", "规格", "库存")),
        ("policy", ("规则", "承诺", "保障", "正品")),
    ]
    for cat, kws in rules:
        if any(k in text for k in kws):
            return cat
    return "general"


def convert(path: str, use_llm: bool = True, title: str | None = None) -> int:
    name = os.path.basename(path)
    display = title or os.path.splitext(name)[0]
    print(f"\n处理: {name}")
    try:
        text = read_file(path)
    except Exception as e:
        print(f"  读取失败: {e}")
        return 0
    text = text.strip()
    if not text:
        print("  文件为空")
        return 0
    print(f"  原文 {len(text)} 字")

    pairs = None
    if use_llm:
        c = LLMClient()
        if not c.available:
            print("  未配置 LLM_API_KEY，改用整篇导入")
            use_llm = False
        else:
            # 长文分段，避免超出上下文
            chunk = text[:8000]
            if len(text) > 8000:
                print(f"  资料较长，只取前 8000 字处理")
            print("  调用 LLM 抽取问答...")
            r = c.chat([{"role": "user", "content": EXTRACT_PROMPT + chunk}],
                       temperature=0.1, max_tokens=2000)
            if r.ok:
                pairs = parse_qa(r.text)
                if pairs:
                    print(f"  抽取到 {len(pairs)} 组问答")
                else:
                    print(f"  LLM 输出无法解析，改用整篇导入")
            else:
                print(f"  LLM 失败: {str(r.error)[:60]}，改用整篇导入")

    if not pairs:
        # 兜底：整篇作为一条通用知识
        pairs = [{"q": os.path.splitext(name)[0] + "|相关资料",
                  "a": re.sub(r"\s+", " ", text)[:2000]}]

    md = make_md(display, pairs, name)
    os.makedirs(OUT, exist_ok=True)
    # 输出文件名用安全的标题（去掉路径分隔符和特殊字符）
    safe = re.sub(r'[\\/:*?"<>|]', "_", display)[:60] or "导入资料"
    out_path = os.path.join(OUT, safe + ".md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"  已写入: {out_path}")
    for p in pairs[:3]:
        print(f"    Q: {p['q'][:40]}")
        print(f"    A: {p['a'][:60]}")
    if len(pairs) > 3:
        print(f"    ... 共 {len(pairs)} 条")
    return len(pairs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="处理单个文件")
    ap.add_argument("--raw", action="store_true", help="不调 LLM，整篇导入")
    a = ap.parse_args()

    os.makedirs(INBOX, exist_ok=True)
    if a.file:
        files = [a.file]
    else:
        files = [os.path.join(INBOX, f) for f in sorted(os.listdir(INBOX))
                 if os.path.isfile(os.path.join(INBOX, f))
                 and not f.startswith(".")]
    if not files:
        print(f"data/inbox 里没有文件")
        print(f"把 .txt / .md / .docx / .csv 放进去，再运行本脚本")
        return 0

    total = 0
    for f in files:
        total += convert(f, use_llm=not a.raw)
    print(f"\n共导入 {total} 条知识")
    print("重启轮询后生效（知识库在启动时加载）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
