"""文档解析：把各种格式的资料转成纯文本。

支持：
  .txt .md          直接读
  .docx             python-docx（含表格）
  .pdf              pypdf 优先，失败退回 PyMuPDF
  .csv .xlsx        pandas / 内置 csv
  .doc（老格式）     不支持，提示另存为 docx

设计原则：
- 任何格式解析失败都给出**可读的中文原因**，不让用户猜
- 单文件大小上限 20MB，避免卡死
- 提取后统一清理多余空行
"""
from __future__ import annotations

import csv
import io
import os
import re

MAX_SIZE = 20 * 1024 * 1024      # 20MB
SUPPORTED = (".txt", ".md", ".docx", ".pdf", ".csv", ".xlsx", ".xls")


class ParseError(Exception):
    """解析失败，消息可直接展示给用户。"""


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _read_txt(path: str) -> str:
    for enc in ("utf-8", "gbk", "gb18030", "utf-16"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _read_docx(path: str) -> str:
    try:
        import docx
    except ImportError:
        raise ParseError("缺少 python-docx，无法读取 Word。请在命令行执行：\n"
                         "pip install python-docx")
    try:
        d = docx.Document(path)
    except Exception as e:
        raise ParseError(f"Word 文件打不开，可能已损坏：{str(e)[:80]}")
    parts: list[str] = []
    for p in d.paragraphs:
        t = p.text.strip()
        if t:
            parts.append(t)
    for i, table in enumerate(d.tables, 1):
        rows = []
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            parts.append(f"\n[表格{i}]\n" + "\n".join(rows))
    return "\n".join(parts)


def _read_pdf(path: str) -> str:
    # 优先 pypdf
    try:
        from pypdf import PdfReader
        try:
            r = PdfReader(path)
            pages = []
            for i, page in enumerate(r.pages, 1):
                t = page.extract_text() or ""
                if t.strip():
                    pages.append(f"[第{i}页]\n{t.strip()}")
            if pages:
                return "\n\n".join(pages)
        except Exception:
            pass
    except ImportError:
        pass

    # 退回 PyMuPDF
    try:
        import fitz
        try:
            doc = fitz.open(path)
            pages = []
            for i, page in enumerate(doc, 1):
                t = page.get_text().strip()
                if t:
                    pages.append(f"[第{i}页]\n{t}")
            doc.close()
            if pages:
                return "\n\n".join(pages)
        except Exception as e:
            raise ParseError(f"PDF 解析失败：{str(e)[:80]}")
    except ImportError:
        pass

    raise ParseError(
        "PDF 读取失败。可能原因：\n"
        "1) 该 PDF 是扫描件（图片），需要 OCR\n"
        "2) 缺少解析库，可执行：pip install pypdf")


def _read_csv(path: str) -> str:
    raw = _read_txt(path)
    try:
        rows = list(csv.reader(io.StringIO(raw)))
    except Exception:
        return raw
    if not rows:
        return raw
    # 第一行当表头，其余拼成 "列名: 值" 形式，便于 LLM 理解
    header = [h.strip() for h in rows[0]]
    lines = []
    for r in rows[1:]:
        pairs = []
        for i, cell in enumerate(r):
            cell = cell.strip()
            if not cell:
                continue
            name = header[i] if i < len(header) and header[i] else f"列{i+1}"
            pairs.append(f"{name}: {cell}")
        if pairs:
            lines.append("；".join(pairs))
    return "\n".join(lines) if lines else raw


def _read_xlsx(path: str) -> str:
    try:
        import pandas as pd
    except ImportError:
        raise ParseError("缺少 pandas/openpyxl，无法读取 Excel。\n"
                         "pip install pandas openpyxl")
    try:
        sheets = pd.read_excel(path, sheet_name=None, dtype=str)
    except Exception as e:
        raise ParseError(f"Excel 打不开：{str(e)[:100]}")
    parts = []
    for name, df in sheets.items():
        if df is None or df.empty:
            continue
        df = df.fillna("")
        parts.append(f"[工作表: {name}]")
        cols = list(df.columns)
        for _, row in df.iterrows():
            pairs = [f"{c}: {str(row[c]).strip()}"
                     for c in cols if str(row[c]).strip()]
            if pairs:
                parts.append("；".join(pairs))
    return "\n".join(parts)


def parse_file(path: str) -> str:
    """把文件转成纯文本。失败抛 ParseError（消息可直接展示）。"""
    if not os.path.exists(path):
        raise ParseError("文件不存在")
    size = os.path.getsize(path)
    if size == 0:
        raise ParseError("文件是空的")
    if size > MAX_SIZE:
        raise ParseError(f"文件太大（{size/1024/1024:.1f}MB），"
                         f"请拆分后上传（上限 20MB）")

    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED:
        raise ParseError(
            f"不支持 {ext} 格式。\n"
            f"支持：{'、'.join(SUPPORTED)}\n"
            "提示：老版 .doc 请用 Word 另存为 .docx")

    try:
        if ext in (".txt", ".md"):
            text = _read_txt(path)
        elif ext == ".docx":
            text = _read_docx(path)
        elif ext == ".pdf":
            text = _read_pdf(path)
        elif ext == ".csv":
            text = _read_csv(path)
        elif ext in (".xlsx", ".xls"):
            text = _read_xlsx(path)
        else:
            raise ParseError(f"不支持 {ext}")
    except ParseError:
        raise
    except Exception as e:
        raise ParseError(f"解析出错：{str(e)[:120]}")

    text = _clean(text)
    if len(text) < 10:
        raise ParseError("从文件中提取到的文字太少，可能是图片或空文档")
    return text
