"""把 docs/设计文档.md 转成排版良好的 DOCX。

只处理本项目文档用到的 Markdown 子集：
  标题 / 段落 / 无序与有序列表 / 表格 / 围栏代码块 / 分隔线 / 行内 **粗体** 与 `代码`
"""
from __future__ import annotations

import os
import re
import sys

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Cm

SRC = "docs/设计文档.md"
OUT = "docs/基于大模型+RAG的电商客服自动应答Agent设计文档.docx"

CJK = "微软雅黑"
MONO = "Consolas"
ACCENT = RGBColor(0x1F, 0x4E, 0x79)
DIM = RGBColor(0x59, 0x59, 0x59)


# ------------------------------------------------------------------ 基础样式

def set_cjk(run, font=CJK):
    run.font.name = font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font)
    rfonts.set(qn("w:ascii"), font)
    rfonts.set(qn("w:hAnsi"), font)


def shade(cell_or_par, hex_fill: str) -> None:
    el = cell_or_par._element
    pr = el.find(qn("w:tcPr"))
    if pr is None:
        pr = OxmlElement("w:tcPr")
        el.append(pr)
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), hex_fill)
    pr.append(sh)


def par_shading(p, hex_fill: str) -> None:
    pPr = p._element.get_or_add_pPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), hex_fill)
    pPr.append(sh)


def par_border(p, color="D9D9D9"):
    pPr = p._element.get_or_add_pPr()
    bd = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "4")
        e.set(qn("w:space"), "4")
        e.set(qn("w:color"), color)
        bd.append(e)
    pPr.append(bd)


def build_styles(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = CJK
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), CJK)
    pf = normal.paragraph_format
    pf.line_spacing = 1.45
    pf.space_after = Pt(6)

    for name, size, color, before, after in (
        ("Heading 1", 17, ACCENT, 20, 10),
        ("Heading 2", 13.5, ACCENT, 16, 8),
        ("Heading 3", 11.5, RGBColor(0x2E, 0x2E, 0x2E), 12, 6),
    ):
        st = doc.styles[name]
        st.font.name = CJK
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.color.rgb = color
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(after)
        st.paragraph_format.keep_with_next = True
        rpr = st.element.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.append(rf)
        rf.set(qn("w:eastAsia"), CJK)

    for sec in doc.sections:
        sec.top_margin = Cm(2.2)
        sec.bottom_margin = Cm(2.2)
        sec.left_margin = Cm(2.4)
        sec.right_margin = Cm(2.4)


# ------------------------------------------------------------------ 行内解析

TOKEN = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")


def _emit(p, text: str, bold: bool = False, size: float | None = None) -> None:
    """把一段纯文本写进段落；bold 为真时整段加粗。"""
    if not text:
        return
    r = p.add_run(text)
    set_cjk(r, CJK)
    if size:
        r.font.size = Pt(size)
    if bold:
        r.bold = True


def add_inline(p, text: str, heading: bool = False, size: float | None = None) -> None:
    """支持 **粗体**、`代码`，以及"粗体内嵌代码"（**`ts` 含义**）这种嵌套。

    heading=True 时：代码部分沿用标题字号与颜色（不用红色等宽），
    否则标题里出现 `checks/check_agent.py` 会突然变小、变红，层级感断裂。
    """
    code_size = Pt(size if size else 9.5)

    def emit_code(fragment: str, bold: bool = False) -> None:
        r = p.add_run(fragment)
        if heading:
            set_cjk(r, CJK)
            r.font.size = code_size
            r.bold = bold or True
            r.font.color.rgb = ACCENT
        else:
            set_cjk(r, MONO)
            r.font.size = code_size
            r.bold = bold or None
            r.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)

    for piece in TOKEN.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            inner = piece[2:-2]
            # 粗体里可能还嵌着 `代码`，要再拆一层，否则反引号会原样显示
            if "`" in inner:
                for sub in re.split(r"(`[^`]+`)", inner):
                    if not sub:
                        continue
                    if sub.startswith("`") and sub.endswith("`") and len(sub) > 2:
                        emit_code(sub[1:-1], bold=True)
                    else:
                        _emit(p, sub, bold=True, size=size)
            else:
                _emit(p, inner, bold=True, size=size)
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            emit_code(piece[1:-1])
        else:
            _emit(p, piece, size=size)


# ------------------------------------------------------------------ 块级渲染

def add_table(doc: Document, rows: list[str]) -> None:
    # 按裸竖线切列：先把转义的 \| 换成占位符，避免被误当分隔符
    cells = []
    for r in rows:
        s = r.strip().strip("|").replace("\\|", "\x00")
        cells.append([c.strip().replace("\x00", "|") for c in s.split("|")])
    header, body = cells[0], cells[2:]
    ncol = len(header)
    t = doc.add_table(rows=1, cols=ncol)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = True

    for i, txt in enumerate(header):
        cell = t.rows[0].cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(2)
        # 表头里的代码列名用正文色加粗，不用代码红：表头是标签，不是代码示例
        add_inline(p, txt, heading=True, size=10)
        for r in p.runs:
            r.bold = True
        shade(cell, "EAF0F7")

    # 表头跨页重复：长表格翻页后仍能看列名
    trPr = t.rows[0]._tr.get_or_add_trPr()
    tblHeader = OxmlElement("w:tblHeader")
    tblHeader.set(qn("w:val"), "true")
    trPr.append(tblHeader)

    for row in body:
        r = t.add_row()
        for i in range(ncol):
            txt = row[i] if i < len(row) else ""
            cell = r.cells[i]
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = 1.25
            add_inline(p, txt, size=9.5)

    # 每一行都不许跨页拆分（必须在所有行加完之后执行）。
    # 长表格可以在行与行之间断开（配合上面的表头重复），但单行被拦腰截断时
    # 前一段留在上页、后一段在下页，读起来像是列错位。
    for row in t.rows:
        rp = row._tr.get_or_add_trPr()
        rp.append(OxmlElement("w:cantSplit"))

    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_code(doc: Document, lines: list[str]) -> None:
    for line in lines:
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        pf.left_indent = Cm(0.3)
        par_shading(p, "F5F6F8")
        r = p.add_run(line if line.strip() else " ")
        set_cjk(r, MONO)
        r.font.size = Pt(8.5)
        r.font.color.rgb = RGBColor(0x24, 0x29, 0x2E)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def hr(doc: Document) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(8)
    pPr = p._element.get_or_add_pPr()
    bd = OxmlElement("w:pBdr")
    e = OxmlElement("w:bottom")
    e.set(qn("w:val"), "single")
    e.set(qn("w:sz"), "6")
    e.set(qn("w:space"), "1")
    e.set(qn("w:color"), "C9D3DF")
    bd.append(e)
    pPr.append(bd)


def add_page_footer(section) -> None:
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r1 = p.add_run("第 ")
    set_cjk(r1, CJK)
    r1.font.size = Pt(9)
    r1.font.color.rgb = DIM

    run = p.add_run()
    set_cjk(run, CJK)
    run.font.size = Pt(9)
    run.font.color.rgb = DIM
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(end)

    r2 = p.add_run(" 页")
    set_cjk(r2, CJK)
    r2.font.size = Pt(9)
    r2.font.color.rgb = DIM


def collect_toc(lines: list[str]) -> list[tuple[int, str]]:
    """收集章级标题，跳过围栏代码块与文档标题本身。

    本文约定：`#` 是文档标题，`##` 是章，`###` 是小节。
    目录只列到章：小节共 40+ 条，纸质目录会溢出两页，
    而 Word 导航窗格已提供完整层级跳转。
    """
    out = []
    in_code = False
    seen_title = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", s)
        if not m:
            continue
        level = len(m.group(1))
        if not seen_title:
            seen_title = True          # 首个 `#` 是文档标题，不入目录
            continue
        if level == 2:
            out.append((2, m.group(2).strip()))
    return out


def add_toc(doc: Document, items: list[tuple[int, str]]) -> None:
    brk = doc.add_paragraph()
    brk.add_run().add_break(WD_BREAK.PAGE)

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(16)
    r = p.add_run("目　　录")
    set_cjk(r)
    r.font.size = Pt(16)
    r.bold = True
    r.font.color.rgb = ACCENT

    for _level, title in items:
        para = doc.add_paragraph()
        pf = para.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(9)
        pf.line_spacing = 1.2
        clean = re.sub(r"`", "", title)
        run = para.add_run(clean)
        set_cjk(run)
        run.font.size = Pt(11)
        run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)

    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def main() -> int:
    with open(SRC, encoding="utf-8") as f:
        text = f.read()
    lines = text.split("\n")

    doc = Document()
    build_styles(doc)
    doc.core_properties.title = "基于大模型 + RAG 的电商客服自动应答 Agent 设计文档"
    doc.core_properties.subject = "系统设计说明书"
    doc.core_properties.version = "v1.0"
    for sec in doc.sections:
        add_page_footer(sec)

    toc = collect_toc(lines)
    toc_done = False

    i = 0
    in_code = False
    code_buf: list[str] = []
    first_h1_done = False

    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip()
        bare = stripped.strip()

        # 围栏代码块
        if bare.startswith("```"):
            if in_code:
                add_code(doc, code_buf)
                code_buf, in_code = [], False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(stripped)
            i += 1
            continue

        if not bare:
            i += 1
            continue

        # 表格
        if bare.startswith("|") and i + 1 < len(lines) and re.match(
                r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            add_table(doc, block)
            continue

        # 分隔线
        if bare in ("---", "***", "___"):
            if first_h1_done and not toc_done:
                add_toc(doc, toc)
                toc_done = True
            else:
                hr(doc)
            i += 1
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", bare)
        if m:
            level, title = len(m.group(1)), m.group(2).strip()
            if level == 1 and not first_h1_done:
                # 封面标题：拆成主标题 + 副标题，避免整句折行难看
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(100)
                p.paragraph_format.space_after = Pt(4)
                r = p.add_run(title.replace(" 设计文档", ""))
                set_cjk(r)
                r.font.size = Pt(22)
                r.bold = True
                r.font.color.rgb = ACCENT

                sub = doc.add_paragraph()
                sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
                sub.paragraph_format.space_after = Pt(28)
                rs = sub.add_run("设 计 文 档")
                set_cjk(rs)
                rs.font.size = Pt(13)
                rs.font.color.rgb = DIM

                first_h1_done = True
                i += 1
                continue
            lvl = min(level - 1, 3) if first_h1_done else level
            p = doc.add_paragraph(style=f"Heading {lvl}")
            hsize = {1: 17, 2: 13.5, 3: 11.5}.get(lvl, 11)
            add_inline(p, title, heading=True, size=hsize)
            i += 1
            continue

        # 列表
        m = re.match(r"^(\s*)[-*]\s+(.*)$", stripped)
        if m:
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.left_indent = Cm(0.75 + len(m.group(1)) // 2 * 0.5)
            add_inline(p, m.group(2))
            i += 1
            continue

        m = re.match(r"^(\s*)(\d+)\.\s+(.*)$", stripped)
        if m:
            # 不用 Word 的 List Number 样式：它会在整个文档里连续累加编号，
            # 导致第 5 章的列表从 29 开始。改用字面编号 + 悬挂缩进。
            num, body_txt = m.group(2), m.group(3)
            p = doc.add_paragraph()
            pf = p.paragraph_format
            pf.space_after = Pt(3)
            pf.left_indent = Cm(0.95 + len(m.group(1)) // 2 * 0.5)
            pf.first_line_indent = Cm(-0.6)
            ps = p.add_run(f"{num}. ")
            set_cjk(ps, CJK)
            add_inline(p, body_txt)
            i += 1
            continue

        # 普通段落（把软换行的连续行合并）
        buf = [bare]
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if (not nxt or nxt.startswith(("#", "|", "```", "- ", "* ", "---"))
                    or re.match(r"^\d+\.\s", nxt)):
                break
            buf.append(nxt)
            j += 1
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = Cm(0)
        add_inline(p, " ".join(buf))
        i = j

    if in_code and code_buf:
        add_code(doc, code_buf)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    doc.save(OUT)
    print(f"saved: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
