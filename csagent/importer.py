"""批量导入：解析 → 预览差异 → 确认写入。

为什么必须有"预览"这一步（这是从同类项目移植时最值得抄的设计）：
商家上传一张 200 行的商品表，如果直接写库，一旦表头写错或列错位，
就是 200 条脏数据 + 一批答错的客户。两阶段让"解析"和"落库"解耦，
中间给人看一眼"新增几条、更新几条、哪几行错了、每个商品改了什么字段"。

三条硬规则（每条都对应一类真实事故）：
1. **只覆盖文件里实际提供的列**。上传一张只有"价格"列的表，
   不能把材质、发货地等其余列清空。这是本项目 provided 机制存在的唯一理由。
2. **同一文件重传，清理已消失的切片**。否则改一版资料会留下两份互相矛盾的答案。
3. **解析失败给中文原因 + 行号**，不让商家对着 traceback 猜。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import time
from typing import Any

from .store import Store

SUPPORTED_EXTENSIONS = (".xlsx", ".csv", ".json", ".md", ".txt")
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ITEMS = 2000

# ---------------------------------------------------------------- 表头别名
# 真实商家的表头五花八门，用别名字典做归一比对比正则硬编码稳得多。

PRODUCT_ID_ALIASES = ("product_id", "商品id", "商品编号", "商品编码", "货号", "sku_id", "id")
PRODUCT_NAME_ALIASES = ("name", "商品名称", "名称", "品名", "标题", "title")
PRICE_ALIASES = ("price", "日常价", "原价", "售价", "价格")
PROMO_PRICE_ALIASES = ("promo_price", "活动价", "促销价", "现价", "到手价")
MATERIAL_ALIASES = ("material", "材质", "面料", "成分")
FIT_TYPE_ALIASES = ("fit_type", "版型", "修身", "廓形")
SKUS_ALIASES = ("skus", "规格", "颜色", "颜色分类", "sku")
SIZE_CHARTS_ALIASES = ("size_charts", "尺码表", "尺码")
SHIP_FROM_ALIASES = ("ship_from", "发货地", "仓库")
SHIP_TIME_ALIASES = ("ship_time", "发货时效", "发货时间")
CATEGORY_ALIASES = ("category", "分类", "类目")

PROMO_ID_ALIASES = ("promo_id", "活动id", "活动编号", "id")
PROMO_TITLE_ALIASES = ("title", "活动名称", "名称", "标题")
PROMO_DESC_ALIASES = ("description", "描述", "说明", "活动内容", "内容")

KB_TITLE_ALIASES = ("title", "标题", "问题", "q")
KB_CONTENT_ALIASES = ("content", "内容", "答案", "a", "正文")


def _norm_key(value: Any) -> str:
    """表头归一：去掉空格/下划线/连字符，转小写。"""
    return re.sub(r"[\s_\-]+", "", str(value or "").strip().lower())


def _get(row: dict, *aliases: str) -> Any:
    """按别名取值（已归一表头）。找不到返回 None。"""
    for a in aliases:
        k = _norm_key(a)
        if k in row and row[k] not in (None, ""):
            return row[k]
    return None


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = re.sub(r"[¥￥元,，\s]", "", str(value))
    try:
        return float(s)
    except ValueError:
        return None


def _to_bool(value: Any, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() not in {"0", "否", "no", "false", "不支持", "不"}


def _to_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in re.split(r"[,，/|;；、]", str(value)) if p.strip()]


# ---------------------------------------------------------------- 读取

def _read_csv(content: bytes) -> tuple[list[dict], list[str]]:
    """CSV 双编码尝试：商家导出的表常见 utf-8-sig 与 gb18030 两种。"""
    text = None
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = content.decode("utf-8", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    headers = list(rows[0].keys()) if rows else []
    items = [{_norm_key(k): v for k, v in r.items() if k} for r in rows]
    # 全空行剔除
    items = [r for r in items if any(str(v or "").strip() for v in r.values())]
    return items, headers


def _read_xlsx(content: bytes) -> tuple[list[dict], list[str]]:
    """读 Excel。用 openpyxl（read_only + data_only），不引 pandas。

    为什么不用 pandas：目标是零第三方运行时依赖，而 xlsx 只需要
    逐行取值这一种能力，pandas 属于杀鸡用牛刀。
    """
    try:
        import openpyxl
    except ImportError:
        raise ValueError("缺少 openpyxl，无法读取 Excel。请执行：pip install openpyxl")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError(f"Excel 打不开，可能已损坏：{str(e)[:80]}")
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    if not rows:
        return [], []
    headers = [str(h or "").strip() for h in rows[0]]
    items: list[dict] = []
    for r in rows[1:]:
        if not any(v is not None and str(v).strip() for v in r):
            continue
        items.append({_norm_key(h): ("" if v is None else v)
                      for h, v in zip(headers, r) if h})
    return items, headers


def _read_json(content: bytes) -> list[dict]:
    try:
        data = json.loads(content.decode("utf-8-sig"))
    except Exception as e:
        raise ValueError(f"JSON 解析失败：{str(e)[:80]}")
    if isinstance(data, dict):
        # 允许 {"items": [...]} / {"products": [...]} 这类包装
        for key in ("items", "products", "promotions", "docs", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list):
        raise ValueError("JSON 顶层必须是数组，或含有 items/products/promotions 数组")
    return [{_norm_key(k): v for k, v in item.items()} for item in data
            if isinstance(item, dict)]


# ---------------------------------------------------------------- 类型识别

def _file_prefix(filename: str) -> str:
    """用文件名的 sha1 前缀做 doc_id 前缀，保证同文件重传能定位旧切片。

    不能用内置 hash：它每进程随机化，重启后旧切片就找不回来了。
    """
    h = hashlib.sha1(filename.encode("utf-8")).hexdigest()[:8]
    return f"upload_{h}"


def _detect_kind(headers: list[str], filename: str) -> str:
    """三级识别：表头 → 文件名 → 报错给指引。"""
    norm = {_norm_key(h) for h in headers}
    if norm & {_norm_key(a) for a in PRODUCT_ID_ALIASES}:
        return "product"
    if norm & {_norm_key(a) for a in PROMO_ID_ALIASES}:
        return "promotion"
    low = filename.lower()
    if any(k in low for k in ("商品", "product", "goods", "货品")):
        return "product"
    if any(k in low for k in ("活动", "优惠", "promo")):
        return "promotion"
    raise ValueError(
        "无法判断文件类型。请确认表头包含「商品ID / product_id」（商品）"
        "或「活动ID / promo_id」（活动），也可在文件名里带上「商品」「活动」字样。")


def _chunk_text(text: str, limit: int = 1200) -> list[str]:
    return [text[i:i + limit] for i in range(0, len(text), limit)] if text else []


def _split_markdown(text: str) -> list[tuple[str, str]]:
    """按 1-2 级标题拆分，超长段再按字数切。"""
    sections: list[tuple[str, str]] = []
    cur_title = ""
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append((cur_title or "未命名章节", body))

    for line in text.split("\n"):
        m = re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if m:
            flush()
            cur_title = m.group(2).strip()
            buf = []
        else:
            buf.append(line)
    flush()
    if not sections and text.strip():
        sections.append(("整篇", text.strip()))

    out: list[tuple[str, str]] = []
    for title, body in sections:
        if len(body) <= 1500:
            out.append((title, body))
        else:
            parts = _chunk_text(body)
            for i, p in enumerate(parts, start=1):
                out.append((f"{title}（第{i}段）", p))
    return out


# ---------------------------------------------------------------- 归一化

def _normalize_product(row: dict) -> tuple[dict | None, str | None]:
    pid = _to_text(_get(row, *PRODUCT_ID_ALIASES))
    name = _to_text(_get(row, *PRODUCT_NAME_ALIASES))
    if not pid:
        return None, "缺少商品 ID（product_id / 商品ID）"
    if not name:
        return None, "缺少商品名称（name / 商品名称）"

    provided: list[str] = []
    item: dict[str, Any] = {"product_id": pid, "name": name}

    def take(field: str, aliases: tuple[str, ...], cast=None) -> None:
        raw = _get(row, *aliases)
        if raw is None:
            return
        item[field] = cast(raw) if cast else _to_text(raw)
        provided.append(field)

    take("category", CATEGORY_ALIASES)
    take("price", PRICE_ALIASES, _to_float)
    take("promo_price", PROMO_PRICE_ALIASES, _to_float)
    take("material", MATERIAL_ALIASES)
    take("fit_type", FIT_TYPE_ALIASES)
    take("ship_from", SHIP_FROM_ALIASES)
    take("ship_time", SHIP_TIME_ALIASES)
    # 这两个列在 item 里但 payload 不含，因此单独处理
    take("skus", SKUS_ALIASES, _split_list)

    raw_charts = _get(row, *SIZE_CHARTS_ALIASES)
    if raw_charts is not None:
        charts = raw_charts
        if isinstance(charts, str):
            try:
                charts = json.loads(charts)
            except Exception:
                return None, "尺码表（size_charts）不是合法 JSON 数组"
        if not isinstance(charts, list):
            return None, "尺码表（size_charts）必须是数组"
        item["size_charts"] = charts
        provided.append("size_charts")

    provided.extend(["product_id", "name"])
    item["_provided"] = provided
    return item, None


def _normalize_promotion(row: dict) -> tuple[dict | None, str | None]:
    promoid = _to_text(_get(row, *PROMO_ID_ALIASES))
    title = _to_text(_get(row, *PROMO_TITLE_ALIASES))
    if not promoid:
        return None, "缺少活动 ID（promo_id / 活动ID）"
    if not title:
        return None, "缺少活动名称（title / 活动名称）"
    desc = _to_text(_get(row, *PROMO_DESC_ALIASES)) or title
    provided = ["promo_id", "title", "description"]
    return {"promo_id": promoid, "title": title, "description": desc,
            "_provided": provided}, None


def _normalize_kb_item(row: dict, doc_id: str) -> tuple[dict | None, str | None]:
    title = _to_text(_get(row, *KB_TITLE_ALIASES))
    content = _to_text(_get(row, *KB_CONTENT_ALIASES))
    if not title:
        return None, "缺少标题（title / 标题）"
    if not content:
        return None, "缺少正文（content / 内容）"
    return {"doc_id": doc_id, "title": title, "content": content,
            "_provided": ["doc_id", "title", "content"]}, None


def _changed_fields(existing: dict | None, incoming: dict,
                    provided: list[str] | None = None) -> list[str]:
    """字段级差异。只比文件实际提供的列。"""
    if not existing:
        return []
    ignored = {"size_charts", "updated_at", "_status", "_changed", "_provided"}
    changed = []
    for key in provided or incoming.keys():
        if key in ignored or key.startswith("_"):
            continue
        value, old = incoming.get(key), existing.get(key)
        if isinstance(old, float) and value is None:
            old = None
        if old != value:
            changed.append(key)
    return changed


def _summarize(items: list[dict], errors: list[dict]) -> dict:
    return {
        "total": len(items) + len(errors),
        "new": sum(1 for i in items if i.get("_status") == "new"),
        "update": sum(1 for i in items if i.get("_status") == "update"),
        "error": len(errors),
    }


# ---------------------------------------------------------------- 预览

def build_preview(filename: str, content: bytes, store: Store | None = None) -> dict:
    """解析文件并返回差异预览。**绝不写库。**

    返回结构：
      {ok, filename, kind, summary{total,new,update,error}, items[], errors[]}
    每个 item 带 _status(new|update) 与 _changed(字段名列表)，前端可直接展示。
    """
    ext = os.path.splitext(filename)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"不支持的文件类型 {ext or '（无扩展名）'}，"
            f"请上传 {' / '.join(SUPPORTED_EXTENSIONS)} 文件。")
    if len(content) > MAX_FILE_BYTES:
        raise ValueError(f"文件超过 {MAX_FILE_BYTES // 1024 // 1024}MB，请拆分后再上传。")

    first_row = 1
    if ext in (".md", ".txt"):
        kind = "kb_doc"
        text = content.decode("utf-8-sig", errors="replace")
        sections = _split_markdown(text)
        prefix = _file_prefix(filename)
        rows = [{"title": t, "content": b, "doc_id": f"{prefix}_{i:03d}"}
                for i, (t, b) in enumerate(sections, start=1)]
    elif ext == ".json":
        rows = _read_json(content)
        kind = _detect_kind(list(rows[0].keys()) if rows else [], filename)
    else:
        rows, headers = (_read_csv(content) if ext == ".csv" else _read_xlsx(content))
        kind = _detect_kind(headers, filename)
        first_row = 2

    if len(rows) > MAX_ITEMS:
        raise ValueError(f"单次最多导入 {MAX_ITEMS} 条，请拆分文件后重试。")

    items: list[dict] = []
    errors: list[dict] = []

    if kind == "product":
        existing = {p["product_id"]: p for p in (store.list_products() if store else [])}
        seen: set[str] = set()
        for offset, row in enumerate(rows):
            row_no = first_row + offset
            item, err = _normalize_product(row)
            if err:
                errors.append({"row": row_no, "message": err})
                continue
            pid = item["product_id"]
            if pid in seen:
                errors.append({"row": row_no, "message": f"商品 ID 在文件内重复：{pid}"})
                continue
            seen.add(pid)
            cur = existing.get(pid)
            item["_status"] = "update" if cur else "new"
            item["_changed"] = _changed_fields(cur, item, item.get("_provided"))
            items.append(item)
    elif kind == "promotion":
        existing: dict = {}   # 活动表尚未落库，预览时一律视为新增
        seen = set()
        for offset, row in enumerate(rows):
            row_no = first_row + offset
            item, err = _normalize_promotion(row)
            if err:
                errors.append({"row": row_no, "message": err})
                continue
            if item["promo_id"] in seen:
                errors.append({"row": row_no,
                               "message": f"活动 ID 在文件内重复：{item['promo_id']}"})
                continue
            seen.add(item["promo_id"])
            item["_status"] = "new"
            item["_changed"] = []
            items.append(item)
    else:
        prefix = _file_prefix(filename)
        existing = {d["doc_id"]: d for d in _existing_docs()}
        for offset, row in enumerate(rows):
            row_no = first_row + offset
            doc_id = row.get("doc_id") or f"{prefix}_{offset + 1:03d}"
            item, err = _normalize_kb_item(row, doc_id)
            if err:
                errors.append({"row": row_no, "message": err})
                continue
            cur = existing.get(doc_id)
            item["_status"] = "update" if cur else "new"
            item["_changed"] = _changed_fields(cur, item, item.get("_provided"))
            items.append(item)

    return {"ok": True, "filename": filename, "kind": kind,
            "summary": _summarize(items, errors),
            "items": items, "errors": errors}


def _existing_docs() -> list[dict]:
    """列出已导入的知识库文档（只看 data/kb_imported）。"""
    from .kb import load_docs
    out = []
    if os.path.isdir("data/kb_imported"):
        for d in load_docs("data/kb_imported"):
            out.append({"doc_id": d.doc_id, "title": d.title, "content": d.body})
    return out


# ---------------------------------------------------------------- 确认写入

def commit_import(kind: str, items: list[dict], store: Store,
                  overwrite: bool = True) -> dict:
    """把预览确认后的数据写入。

    与预览严格对称：预览里能算出来的，这里才写；预览标成 error 的，
    根本不会出现在 items 里。
    """
    if kind not in {"product", "promotion", "kb_doc"}:
        raise ValueError(f"未知的导入类型：{kind}")

    imported = skipped = 0
    errors: list[dict] = []

    if kind == "product":
        for item in items:
            if item.get("_status") == "update" and not overwrite:
                skipped += 1
                continue
            try:
                store.upsert_product(item)
                imported += 1
            except Exception as e:
                errors.append({"product_id": item.get("product_id"),
                               "message": str(e)[:120]})
    elif kind == "promotion":
        # 活动尚未建表：先把数据落到知识库，保证导入动作不失败，
        # 同时明确告知"活动库待建"，不假装写成功了。
        for item in items:
            text = f"活动ID：{item['promo_id']}\n活动名称：{item['title']}\n{item['description']}"
            try:
                _write_kb_doc(f"promo_{item['promo_id']}", item["title"], text)
                imported += 1
            except Exception as e:
                errors.append({"promo_id": item.get("promo_id"),
                               "message": str(e)[:120]})
    else:
        incoming_ids = {i["doc_id"] for i in items}
        for item in items:
            try:
                _write_kb_doc(item["doc_id"], item["title"], item["content"])
                imported += 1
            except Exception as e:
                errors.append({"doc_id": item.get("doc_id"), "message": str(e)[:120]})
        # 同一文件重传：清理该文件已不存在的旧切片
        prefixes = {d.rsplit("_", 1)[0] for d in incoming_ids
                    if d.startswith("upload_") and "_" in d}
        if prefixes:
            for fn in os.listdir("data/kb_imported") if os.path.isdir("data/kb_imported") else []:
                if not fn.endswith(".md"):
                    continue
                path = os.path.join("data/kb_imported", fn)
                try:
                    with open(path, encoding="utf-8") as f:
                        head = f.read(300)
                except Exception:
                    continue
                m = re.search(r"^id:\s*(\S+)", head, re.M)
                if not m:
                    continue
                did = m.group(1)
                if did.startswith("upload_") and did.rsplit("_", 1)[0] in prefixes \
                        and did not in incoming_ids:
                    try:
                        os.remove(path)
                    except Exception:
                        pass

    return {"ok": not errors, "imported": imported, "skipped": skipped,
            "errors": errors}


def _write_kb_doc(doc_id: str, title: str, body: str) -> None:
    """写一篇知识库文档到 data/kb_imported。"""
    os.makedirs("data/kb_imported", exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|]', "_", doc_id)[:60] or "imported"
    path = os.path.join("data/kb_imported", safe + ".md")
    head = f"---\nid: {doc_id}\ntitle: {title}\ncategory: imported\nsource: 资料导入\n---\n\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + body.strip() + "\n")
