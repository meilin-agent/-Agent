"""桌面客户端的 REST API。

设计原则：
- 只读接口不写库（避免监控页面把数据搞乱）
- 写接口都有明确返回，失败给原因
- 所有接口返回 JSON，前端统一处理
"""
from __future__ import annotations

import json
import os
import shutil
import time
from typing import Any

from ..agent import Agent, Policy
from ..generator import LLMGenerator
from ..kb import KnowledgeBase, RetrievalConfig, load_docs_all
from ..llm import LLMClient
from ..store import Store

INBOX = "data/inbox"
KB_DIRS = ("data/kb", "data/kb_imported")


# ---------------------------------------------------------------- 监控台

def state(store: Store) -> dict:
    """监控台数据（沿用原 dashboard 口径）。"""
    from ..dashboard.server import build_state
    return build_state(store)


# ---------------------------------------------------------------- 知识库

def kb_list() -> dict:
    """列出所有知识库文档，按来源分组。"""
    from ..kb import load_docs
    out = []
    for d in KB_DIRS:
        if not os.path.isdir(d):
            continue
        for doc in load_docs(d):
            out.append({
                "doc_id": doc.doc_id,
                "title": doc.title,
                "category": doc.category,
                "source": doc.meta.get("source", "手写"),
                "origin": "手写" if d == "data/kb" else "导入",
                "dir": d,
                "chars": len(doc.body),
                "questions": doc.body.count("Q:") + doc.body.count("Q："),
            })
    return {"items": out, "total": len(out)}


def kb_read(doc_id: str) -> dict:
    from ..kb import load_docs
    for d in KB_DIRS:
        if not os.path.isdir(d):
            continue
        for doc in load_docs(d):
            if doc.doc_id == doc_id:
                return {"ok": True, "doc_id": doc_id, "title": doc.title,
                        "category": doc.category, "body": doc.body,
                        "source": doc.meta.get("source", "")}
    return {"ok": False, "error": "not_found"}


def kb_delete(doc_id: str) -> dict:
    """只允许删除导入的文档，手写的保护起来。"""
    if not os.path.isdir("data/kb_imported"):
        return {"ok": False, "error": "no_imported_dir"}
    for fn in os.listdir("data/kb_imported"):
        if not fn.endswith(".md"):
            continue
        path = os.path.join("data/kb_imported", fn)
        try:
            with open(path, encoding="utf-8") as f:
                head = f.read(400)
        except Exception:
            continue
        if f"id: {doc_id}" in head:
            os.remove(path)
            return {"ok": True, "removed": fn}
    return {"ok": False, "error": "not_found_or_protected"}


def kb_import_text(name: str, text: str, use_llm: bool = True) -> dict:
    """把一段文本转成知识库文档（复用 import_kb 的逻辑）。

    name 会作为知识库条目的标题，所以传原始文件名而不是临时名。
    """
    import importlib
    mod = importlib.import_module("tools.import_kb")
    tmp = os.path.join(INBOX, f"__api_{int(time.time()*1000)}.txt")
    os.makedirs(INBOX, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        n = mod.convert(tmp, use_llm=use_llm, title=name)
        return {"ok": True, "pairs": n, "title": name}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass


def kb_upload(filename: str, data_b64: str, use_llm: bool = True) -> dict:
    """接收前端上传的文件（base64），解析后转成知识库文档。

    为什么要 base64：纯标准库的 http.server 不做 multipart 解析，
    前端用 FileReader 读成 base64 再 POST，省掉手写 multipart 的麻烦。
    """
    import base64
    import tempfile

    from ..docparse import ParseError, parse_file

    if not filename:
        return {"ok": False, "error": "缺少文件名"}
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".txt", ".md", ".docx", ".pdf", ".csv", ".xlsx", ".xls"):
        return {"ok": False,
                "error": f"不支持 {ext} 格式。支持 txt / md / docx / pdf / csv / xlsx"}

    try:
        raw = base64.b64decode(data_b64)
    except Exception:
        return {"ok": False, "error": "文件数据损坏，请重新上传"}
    if len(raw) > 20 * 1024 * 1024:
        return {"ok": False, "error": "文件超过 20MB，请拆分后上传"}

    # 落临时文件再解析（docx/pdf 库都需要路径）
    tmpdir = "data/tmp_upload"
    os.makedirs(tmpdir, exist_ok=True)
    tmp = os.path.join(tmpdir, f"up_{int(time.time()*1000)}{ext}")
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
        text = parse_file(tmp)
    except ParseError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"解析失败：{str(e)[:120]}"}
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass

    # 复用文本导入流程
    base = os.path.splitext(os.path.basename(filename))[0]
    r = kb_import_text(base, text, use_llm=use_llm)
    r["chars"] = len(text)
    r["filename"] = filename
    return r


def kb_test(query: str, top_k: int = 3) -> dict:
    """测试检索：给定问题，返回命中的知识条目和最终回复。"""
    from ..embedder import get_embedder
    emb, _kind, _detail = get_embedder()
    kb = KnowledgeBase(load_docs_all(), embedder=emb)
    hits = kb.search(query, RetrievalConfig(top_k=top_k))
    llm = LLMClient()
    agent = Agent(kb, RetrievalConfig(top_k=top_k),
                  generator=LLMGenerator(llm) if llm.available else None)
    r = agent.reply(query)
    return {
        "query": query,
        "hits": [{"chunk_id": h.chunk.chunk_id, "title": h.chunk.title,
                  "question": h.chunk.question, "signal": round(h.signal, 3),
                  "text": h.chunk.text[:200]} for h in hits],
        "reply": {"text": r.text, "intent": r.intent,
                  "confidence": round(r.confidence, 3),
                  "handoff": r.handoff, "reason": r.handoff_reason,
                  "method": r.trace.get("method", "")},
    }


# ---------------------------------------------------------------- 会话

def conversations(store: Store, limit: int = 50) -> dict:
    rows = store.rows(
        "SELECT session_id, COUNT(*) n, MAX(recv_ts) last_ts "
        "FROM messages GROUP BY session_id ORDER BY last_ts DESC LIMIT ?",
        (limit,))
    out = []
    for r in rows:
        sess = store.session(r["session_id"])
        last = store.rows(
            "SELECT content, sender_type FROM messages WHERE session_id=? "
            "ORDER BY recv_ts DESC LIMIT 1", (r["session_id"],))
        out.append({
            "conv_id": r["session_id"],
            "messages": r["n"],
            "last_ts": r["last_ts"],
            "auto_reply": sess.auto_reply,
            "takeover_by": sess.takeover_by,
            "last_text": (last[0]["content"][:60] if last else ""),
            "last_role": (last[0]["sender_type"] if last else ""),
        })
    return {"items": out}


def conversation_detail(store: Store, conv_id: str) -> dict:
    msgs = store.rows(
        "SELECT msg_id, content, sender_type, recv_ts FROM messages "
        "WHERE session_id=? ORDER BY recv_ts, rowid LIMIT 200", (conv_id,))
    decs = store.rows(
        "SELECT * FROM decisions WHERE session_id=? ORDER BY answer_ts LIMIT 200",
        (conv_id,))
    return {"conv_id": conv_id, "messages": msgs, "decisions": decs}


def set_auto_reply(store: Store, conv_id: str, enabled: bool) -> dict:
    sess = store.session(conv_id)
    sess.auto_reply = enabled
    if enabled:
        sess.takeover_by = None
    else:
        sess.takeover_by = "manual"
    store.save_session(sess)
    store.add_event("takeover" if not enabled else "start",
                    f"会话 {conv_id} 自动回复{'已恢复' if enabled else '已暂停'}",
                    session_id=conv_id, conv_id=conv_id)
    return {"ok": True, "auto_reply": enabled}


# ---------------------------------------------------------------- 设置

def get_settings() -> dict:
    """返回可编辑配置。API key 脱敏，不原样回传。"""
    from ..config import load, mask_key
    c = load()
    key = c.get("llm_api_key", "")
    return {
        "settings": {
            **{k: v for k, v in c.items() if k != "llm_api_key"},
            "llm_api_key_masked": mask_key(key),
            "llm_api_key_set": bool(key),
        }
    }


def update_settings(patch: dict) -> dict:
    """保存配置。空字符串的 llm_api_key 表示"不修改"。

    这样前端不需要把真实 key 回传，避免明文在网络上传输。
    """
    from ..config import load, save
    p = dict(patch or {})
    if p.get("llm_api_key", None) == "":
        p.pop("llm_api_key", None)
    if p.get("clear_llm_api_key"):
        p["llm_api_key"] = ""
        p.pop("clear_llm_api_key", None)
    cfg = save(p)
    from ..config import mask_key
    return {"ok": True, "settings": {
        **{k: v for k, v in cfg.items() if k != "llm_api_key"},
        "llm_api_key_masked": mask_key(cfg.get("llm_api_key", "")),
        "llm_api_key_set": bool(cfg.get("llm_api_key")),
    }}


def llm_status(test: bool = False) -> dict:
    """LLM 状态。test=True 时真的发一次请求验证连通性。"""
    from ..config import load, mask_key
    c = load()
    key = c.get("llm_api_key", "")
    out = {
        "configured": bool(key),
        "masked": mask_key(key),
        "model": c.get("llm_model", ""),
        "base_url": c.get("llm_base_url", ""),
    }
    if not test or not key:
        return out
    from ..llm import LLMClient
    cli = LLMClient()
    r = cli.chat([{"role": "user", "content": "只回复两个字：正常"}],
                 temperature=0.0, max_tokens=16)
    out["reachable"] = r.ok
    if r.ok:
        out["sample"] = r.text[:40]
        out["tokens"] = {"prompt": r.prompt_tokens,
                         "completion": r.completion_tokens}
    else:
        out["error"] = str(r.error)[:200]
    return out


def available_models() -> dict:
    """给常见服务商一个预设列表，方便商家选。"""
    return {"presets": [
        {"name": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
         "model": "deepseek-chat"},
        {"name": "阿里云百炼（通义千问）",
         "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
         "model": "qwen-plus"},
        {"name": "智谱 GLM",
         "base_url": "https://open.bigmodel.cn/api/paas/v4",
         "model": "glm-4-flash"},
        {"name": "OpenAI", "base_url": "https://api.openai.com/v1",
         "model": "gpt-4o-mini"},
        {"name": "Moonshot（Kimi）", "base_url": "https://api.moonshot.cn/v1",
         "model": "moonshot-v1-8k"},
    ]}


# ---------------------------------------------------------------- 错误日志

def recent_errors(store: Store, limit: int = 30) -> dict:
    rows = store.rows(
        "SELECT ts, kind, detail, conv_id FROM events "
        "WHERE kind='error' OR level='error' ORDER BY id DESC LIMIT ?", (limit,))
    return {"items": rows}


# ---------------------------------------------------------------- 商品库

def products(store: Store) -> dict:
    items = store.list_products()
    return {"items": items, "total": len(items)}


def save_product(store: Store, body: dict) -> dict:
    """新增/更新商品。size_charts 传 null 表示"不动尺码表"。"""
    pid = str(body.get("product_id") or "").strip()
    if not pid:
        return {"ok": False, "error": "商品 ID 不能为空"}
    name = str(body.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "商品名称不能为空"}
    payload = {k: v for k, v in body.items() if v is not None}
    payload["product_id"] = pid
    payload["name"] = name
    try:
        store.upsert_product(payload)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    store.add_event("catalog", f"保存商品 {pid} {name[:20]}")
    return {"ok": True, "product_id": pid}


def delete_product(store: Store, product_id: str) -> dict:
    if not store.delete_product(product_id):
        return {"ok": False, "error": "商品不存在"}
    store.add_event("catalog", f"删除商品 {product_id}")
    return {"ok": True, "product_id": product_id}


# ---------------------------------------------------------------- 批量导入

def import_preview(store: Store, filename: str, data_b64: str) -> dict:
    """解析文件并返回差异预览。**不写库**。"""
    import base64
    from ..importer import build_preview
    if not filename:
        return {"ok": False, "error": "缺少文件名"}
    try:
        raw = base64.b64decode(data_b64 or "")
    except Exception:
        return {"ok": False, "error": "文件数据损坏，请重新上传"}
    if not raw:
        return {"ok": False, "error": "文件内容为空"}
    try:
        return build_preview(filename, raw, store)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"解析失败：{str(e)[:160]}"}


def import_commit(store: Store, kind: str, items: list[dict],
                  overwrite: bool = True) -> dict:
    from ..importer import commit_import
    try:
        r = commit_import(kind, items or [], store, overwrite=overwrite)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if r.get("imported"):
        store.add_event("import", f"导入 {kind} {r['imported']} 条")
    return r


# ---------------------------------------------------------------- 审批队列

def outbox_list(store: Store, status: str = "pending", limit: int = 50) -> dict:
    items = store.outbox(status=status or None)
    return {"items": items[:limit], "total": len(items)}


def outbox_approve(store: Store, item_id: int) -> dict:
    """人工确认后放行。

    注意：这里只把状态置为 approved，真正发送由轮询器执行。
    Web 进程不直接驱动浏览器 —— 否则会出现两个进程同时点点点。
    """
    rows = [r for r in store.outbox() if r["id"] == item_id]
    if not rows:
        return {"ok": False, "error": "记录不存在"}
    rec = rows[0]
    if rec["status"] not in ("pending", "failed"):
        return {"ok": False, "error": f"当前状态 {rec['status']} 不可发送"}
    if not (rec["text"] or "").strip():
        return {"ok": False, "error": "回复内容为空，请先编辑"}
    store.update_outbox(item_id, status="approved", reason="已人工确认")
    store.add_event("approve", f"人工确认发送 #{item_id}", conv_id=rec["session_id"])
    return {"ok": True, "item_id": item_id}


def outbox_skip(store: Store, item_id: int, reason: str = "") -> dict:
    rows = [r for r in store.outbox() if r["id"] == item_id]
    if not rows:
        return {"ok": False, "error": "记录不存在"}
    store.update_outbox(item_id, status="skipped",
                        reason=reason or "人工忽略")
    store.add_event("skip", f"人工忽略 #{item_id} {reason}".strip(),
                    conv_id=rows[0]["session_id"])
    return {"ok": True, "item_id": item_id}


def outbox_update(store: Store, item_id: int, text: str) -> dict:
    """人工改稿。改完仍留在队列里等确认，不自动放行。"""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "内容不能为空"}
    rows = [r for r in store.outbox() if r["id"] == item_id]
    if not rows:
        return {"ok": False, "error": "记录不存在"}
    # 改稿必须重新过一遍护栏：人工编辑可能引入违禁词
    from ..guard import scan
    res = scan(text)
    store.update_outbox(item_id, text=text, status="pending",
                        reason="已人工修改，待确认")
    return {"ok": True, "item_id": item_id, "guard": res}


# ---------------------------------------------------------------- 人机协同

def conv_states(store: Store) -> dict:
    return {"items": store.handoff_convs()}


def takeover(store: Store, conv_id: str, by: str = "manual",
             minutes: int = 0) -> dict:
    """人工接管：暂停该会话的自动回复。"""
    if not conv_id:
        return {"ok": False, "error": "缺少会话 ID"}
    import time as _t
    store.save_conv_state(conv_id, handoff_active=True,
                          handoff_reason=f"人工接管（{by}）",
                          handoff_at=_t.time(),
                          human_takeover_until=(_t.time() + minutes * 60
                                                if minutes else None))
    store.add_event("takeover", f"会话 {conv_id} 转为人工接管", conv_id=conv_id)
    return {"ok": True, "conv_id": conv_id, "handoff_active": True}


def release_ai(store: Store, conv_id: str) -> dict:
    """交回 AI：解除锁定，并把积压的待确认草稿标记为忽略。"""
    if not conv_id:
        return {"ok": False, "error": "缺少会话 ID"}
    r = store.clear_handoff(conv_id, resolve_outbox=True)
    store.add_event("takeover", f"会话 {conv_id} 已交回 AI 托管", conv_id=conv_id)
    return {"ok": True, **r}


# ---------------------------------------------------------------- 护栏规则

def guard_rules() -> dict:
    from ..guard import load_rules
    return {"rules": load_rules()}


def save_guard_rules(body: dict) -> dict:
    from ..guard import save_rules
    rules = body.get("rules") if isinstance(body.get("rules"), dict) else body
    try:
        return {"ok": True, "rules": save_rules(rules)}
    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}


def guard_check(text: str) -> dict:
    """单次合规扫描。前端"复制前/保存前"复检都调它。"""
    from ..guard import scan
    if not (text or "").strip():
        return {"ok": False, "error": "内容为空"}
    return {"ok": True, **scan(text)}
