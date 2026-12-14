"""Web API 全路由自检（HTTP 层，端到端）。

为什么需要这一套：
`check_dashboard.py` 只覆盖了监控台的三条路由，`check_poller_flow.py` 走的是
轮询器内部调用——**没有任何一套自检在 HTTP 层把 31 条路由全部打一遍**。
而 `web/app.py` 的路由是手写 if 分支，改一个缩进或漏一层 store.close()
都不会被现有自检发现。

本套自检的定位是**重构前的回归网**：先钉死每条路由的契约
（状态码、响应形状、副作用），之后才能安全地把 17 处
`s = self._store() / try / finally` 样板抽成上下文管理器。

隔离性（重要）：
- 数据库用独立的临时文件。
- `config.SETTINGS_FILE`、`guard.GUARD_FILE` 临时指向临时目录并在退出时还原，
  否则自检会把测试值写进用户真实的 data/settings.json。
- 护栏规则与 config 缓存在测完后 `invalidate()`。
- `/api/kb/test` 会读真实 API Key 发网络请求，本套用 `use_llm=False` 的等价断言
  并显式跳过联网分支，保证离线可跑、结果确定。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from csagent.store import Store
from csagent.web.app import make_handler

DB = "data/_check_web_api.db"
TMP = "data/_check_web_api_tmp"


def fresh(path: str) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass
        except PermissionError:
            # 文件被占用说明上一轮的连接没关干净 —— 这正是重构最易引入的
            # 资源泄漏，让人一眼看懂而不是对着 traceback 猜。
            raise SystemExit(
                f"无法清理 {path}{suffix}：仍有连接未关闭。"
                "疑似有 handlers 漏了 store.close()（资源泄漏）。")


def db_handles(path: str) -> int:
    """探测还有多少连接在被占用（Windows 上删除即探针）。

    返回无法删除的文件数：>0 说明有连接泄漏。
    """
    n = 0
    for suffix in ("", "-wal", "-shm"):
        target = path + suffix
        if not os.path.exists(target):
            continue
        try:
            os.remove(target)
        except PermissionError:
            n += 1
        except OSError:
            n += 1
    return n


def seed(db: str) -> None:
    """写入足够的数据，让每条读接口都有真实内容可返回。"""
    s = Store(db)
    s.add_heartbeat(1, 2, 1, 1, 0, 0, 500.0)
    s.add_event("reply", "已回复", conv_id="c1")
    s.add_decision("m1", "c1", "size", 0.8, False, None, 0.9, 1.0, 5.0)
    s.conn.execute(
        "INSERT OR IGNORE INTO messages(msg_id,session_id,content,ts,sender_type,"
        "msg_type,recv_ts,user_id) VALUES(?,?,?,?,?,?,?,?)",
        ("u1", "c1", "多久发货", time.time(), "user", "text", time.time(), "u"))
    s.conn.commit()
    s.upsert_product({"product_id": "P1", "name": "纯棉T恤", "price": 89.0,
                      "size_charts": [{"size_label": "M", "height_min": 155,
                                       "height_max": 160}]})
    s.add_outbox("c1", "48小时内发出", status="pending", reason="待确认",
                 intent="shipment", confidence=0.8)
    s.save_conv_state("c2", handoff_active=True, handoff_reason="人工接管")
    s.close()


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    # ---------------------------------------------------------- 隔离准备
    fresh(DB)
    shutil.rmtree(TMP, ignore_errors=True)
    os.makedirs(TMP, exist_ok=True)
    os.makedirs("data/kb", exist_ok=True)

    from csagent import config as cfg_mod
    from csagent import guard as guard_mod

    orig_settings = cfg_mod.SETTINGS_FILE
    orig_guard = guard_mod.GUARD_FILE
    tmp_settings = os.path.join(TMP, "settings.json")
    tmp_guard = os.path.join(TMP, "forbidden_words.json")

    # 先备份用户真实文件，避免自检污染
    backup_guard = None
    if os.path.exists(orig_guard):
        with open(orig_guard, encoding="utf-8") as f:
            backup_guard = f.read()

    seed(DB)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(DB))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    time.sleep(0.4)
    base = f"http://127.0.0.1:{port}"

    def get(path: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(base + path, timeout=15) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def post(path: str, body: dict | None = None) -> tuple[int, str]:
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request(base + path, data=data,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def jget(path: str) -> dict:
        code, body = get(path)
        return json.loads(body) if body else {}

    try:
        cfg_mod.SETTINGS_FILE = tmp_settings
        guard_mod.GUARD_FILE = tmp_guard
        guard_mod.invalidate()

        # ------------------------------------------------------ 静态与存活
        code, html = get("/")
        ck("GET / 返回页面", code == 200 and "客服 Agent" in html, str(code))
        ck("页面含全部页签",
           all(f'data-page="{p}"' in html for p in
               ("monitor", "outbox", "catalog", "kb", "sandbox", "conv",
                "guard", "settings", "about")), "")
        ck("页面含新增区块",
           all(f'id="page-{p}"' in html for p in
               ("outbox", "catalog", "guard")), "")

        code, body = get("/index.html")
        ck("GET /index.html 同样返回页面", code == 200 and len(body) > 1000)

        code, body = get("/health")
        ck("GET /health", code == 200 and json.loads(body)["ok"] is True, str(code))

        # ------------------------------------------------------ 只读接口
        code, body = get("/api/state")
        d = json.loads(body)
        ck("GET /api/state", code == 200 and "metrics" in d and "events" in d,
           str(code))

        code, body = get("/api/kb")
        d = json.loads(body)
        ck("GET /api/kb 返回 items", code == 200 and isinstance(d.get("items"), list))

        docs = d.get("items") or []
        if docs:
            code, body = get(f"/api/kb/doc?id={docs[0]['doc_id']}")
            ck("GET /api/kb/doc 命中", code == 200 and json.loads(body)["ok"] is True)

        code, body = get("/api/kb/doc?id=__not_exist__")
        ck("GET /api/kb/doc 不存在返回 ok=False",
           code == 200 and json.loads(body)["ok"] is False, str(code))

        code, body = get("/api/conversations")
        d = json.loads(body)
        ck("GET /api/conversations", code == 200 and len(d.get("items", [])) >= 1,
           str(d.get("items")))

        code, body = get("/api/conversation?id=c1")
        d = json.loads(body)
        ck("GET /api/conversation 返回消息与决策",
           code == 200 and d.get("messages") and d.get("decisions"), "")

        code, body = get("/api/settings")
        d = json.loads(body)
        ck("GET /api/settings 不回传明文 Key",
           code == 200 and "llm_api_key" not in d.get("settings", {}), "")
        ck("GET /api/settings 提供脱敏字段",
           "llm_api_key_masked" in d.get("settings", {}))

        code, body = get("/api/llm")
        ck("GET /api/llm", code == 200 and "configured" in json.loads(body))

        code, body = get("/api/llm/presets")
        d = json.loads(body)
        ck("GET /api/llm/presets 返回 5 个预设", len(d.get("presets", [])) == 5,
           str(len(d.get("presets", []))))

        code, body = get("/api/errors")
        ck("GET /api/errors", code == 200 and isinstance(
            json.loads(body).get("items"), list))

        code, body = get("/api/products")
        d = json.loads(body)
        ck("GET /api/products 含种子商品",
           code == 200 and any(p["product_id"] == "P1" for p in d["items"]),
           str([p["product_id"] for p in d.get("items", [])]))
        ck("商品带结构化尺码表",
           any(p.get("size_charts") for p in d["items"]), "")

        code, body = get("/api/outbox?status=pending")
        d = json.loads(body)
        ck("GET /api/outbox 返回待确认",
           code == 200 and len(d.get("items", [])) == 1, str(d.get("total")))

        code, body = get("/api/outbox?status=sent")
        ck("GET /api/outbox 可按状态过滤",
           code == 200 and len(json.loads(body).get("items", [])) == 0)

        code, body = get("/api/handoffs")
        d = json.loads(body)
        ck("GET /api/handoffs 返回接管会话",
           code == 200 and len(d.get("items", [])) == 1, str(d.get("items")))

        code, body = get("/api/guard/rules")
        d = json.loads(body)
        ck("GET /api/guard/rules", code == 200
           and "overpromise_patterns" in d.get("rules", {}))

        # ------------------------------------------------------ 404
        code, _ = get("/api/nope")
        ck("GET 未知 /api 路径 404", code == 404, str(code))
        code, _ = post("/api/nope")
        ck("POST 未知 /api 路径 404", code == 404, str(code))

        # ------------------------------------------------------ 商品写入
        code, body = post("/api/products/save", {
            "product_id": "P2", "name": "亚麻衬衫", "price": 159.0})
        ck("POST /api/products/save", code == 200 and json.loads(body)["ok"] is True,
           body[:100])

        code, body = post("/api/products/save", {"product_id": "", "name": "x"})
        ck("空商品 ID 被拒", json.loads(body)["ok"] is False, body[:80])

        code, body = post("/api/products/save", {"product_id": "P3", "name": ""})
        ck("空商品名被拒", json.loads(body)["ok"] is False, body[:80])

        code, body = get("/api/products")
        ck("商品已写入",
           any(p["product_id"] == "P2" for p in json.loads(body)["items"]))

        code, body = post("/api/products/delete", {"product_id": "P2"})
        ck("POST /api/products/delete", json.loads(body)["ok"] is True, body[:80])

        code, body = post("/api/products/delete", {"product_id": "__none__"})
        ck("删除不存在商品返回失败", json.loads(body)["ok"] is False, body[:80])

        # ------------------------------------------------------ 导入两阶段
        csv_text = "商品ID,商品名称,价格\nP9,新款卫衣,199\n"
        b64 = base64.b64encode(csv_text.encode("utf-8")).decode()
        code, body = post("/api/import/preview",
                          {"filename": "商品.csv", "data": b64})
        pv = json.loads(body)
        ck("POST /api/import/preview", code == 200 and pv.get("ok") is True,
           body[:120])
        ck("预览识别为商品表", pv.get("kind") == "product", str(pv.get("kind")))
        ck("预览统计正确", pv.get("summary", {}).get("new") == 1,
           str(pv.get("summary")))

        # 关键：预览不得写库
        code, body = get("/api/products")
        ck("预览不写库",
           not any(p["product_id"] == "P9" for p in json.loads(body)["items"]), "")

        code, body = post("/api/import/commit",
                          {"kind": pv["kind"], "items": pv["items"]})
        ck("POST /api/import/commit", json.loads(body).get("imported") == 1, body[:100])

        code, body = get("/api/products")
        ck("确认后已写入",
           any(p["product_id"] == "P9" for p in json.loads(body)["items"]), "")

        code, body = post("/api/import/preview",
                          {"filename": "x.exe", "data": b64})
        ck("不支持的文件类型被拒",
           json.loads(body).get("ok") is False, body[:100])

        code, body = post("/api/import/commit", {"kind": "__bad__", "items": []})
        ck("未知导入类型被拒",
           json.loads(body).get("ok") is False, body[:100])

        # ------------------------------------------------------ 审批队列
        code, body = get("/api/outbox?status=pending")
        item = json.loads(body)["items"][0]

        code, body = post("/api/outbox/update",
                          {"item_id": item["id"], "text": "改过的内容"})
        ck("POST /api/outbox/update", json.loads(body)["ok"] is True, body[:100])
        ck("改稿后回传护栏结果", "guard" in json.loads(body))

        code, body = post("/api/outbox/update",
                          {"item_id": item["id"], "text": ""})
        ck("空改稿被拒", json.loads(body)["ok"] is False, body[:80])

        code, body = post("/api/outbox/approve", {"item_id": item["id"]})
        ck("POST /api/outbox/approve", json.loads(body)["ok"] is True, body[:100])

        code, body = get("/api/outbox?status=approved")
        ck("确认后状态为 approved",
           len(json.loads(body)["items"]) == 1, body[:100])

        code, body = post("/api/outbox/approve", {"item_id": item["id"]})
        ck("重复确认被拒",
           json.loads(body)["ok"] is False, body[:100])

        code, body = post("/api/outbox/approve", {"item_id": 99999})
        ck("确认不存在记录返回失败", json.loads(body)["ok"] is False, body[:80])

        code, body = post("/api/outbox/skip", {"item_id": item["id"]})
        ck("POST /api/outbox/skip", json.loads(body)["ok"] is True, body[:100])

        # ------------------------------------------------------ 人机协同
        code, body = post("/api/takeover/human",
                          {"conv_id": "c9", "minutes": 5})
        ck("POST /api/takeover/human", json.loads(body)["ok"] is True, body[:100])

        code, body = get("/api/handoffs")
        ck("接管后出现在 handoffs",
           any(x["conv_id"] == "c9" for x in json.loads(body)["items"]), "")

        code, body = post("/api/takeover/ai", {"conv_id": "c9"})
        ck("POST /api/takeover/ai", json.loads(body)["ok"] is True, body[:100])

        code, body = get("/api/handoffs")
        ck("交回后不再出现在 handoffs",
           not any(x["conv_id"] == "c9" for x in json.loads(body)["items"]), "")

        code, body = post("/api/takeover/human", {"conv_id": ""})
        ck("空 conv_id 被拒", json.loads(body)["ok"] is False, body[:80])

        # 旧接口仍在（不应被新接口取代）
        code, body = post("/api/takeover",
                          {"conv_id": "c10", "enabled": False})
        ck("旧 /api/takeover 兼容", json.loads(body)["ok"] is True, body[:100])

        # ------------------------------------------------------ 护栏
        code, body = post("/api/guard/check", {"text": "亲，加我微信给您优惠"})
        d = json.loads(body)
        ck("POST /api/guard/check 命中站外导流", d["passed"] is False, body[:120])
        ck("软化结果可读", "【需核实:" in d.get("sanitized_reply", ""),
           d.get("sanitized_reply", "")[:60])

        code, body = post("/api/guard/check", {"text": "这款不会起球"})
        ck("否定句不误伤", json.loads(body)["passed"] is True, body[:120])

        code, body = post("/api/guard/check", {"text": ""})
        ck("空文本被拒", json.loads(body)["ok"] is False, body[:80])

        rules = {"overpromise_patterns": [
                     {"label": "测试红线", "strict": True, "pattern": "测试专有词"}],
                 "high_risk_handoff_keywords": ["测试高危"]}
        code, body = post("/api/guard/rules", {"rules": rules})
        ck("POST /api/guard/rules", json.loads(body)["ok"] is True, body[:120])

        code, body = post("/api/guard/check", {"text": "这里有测试专有词"})
        ck("新规则立即生效", json.loads(body)["passed"] is False, body[:120])

        code, body = get("/api/guard/rules")
        ck("规则已持久化到临时文件",
           os.path.exists(tmp_guard) and
           "测试专有词" in open(tmp_guard, encoding="utf-8").read(), "")

        # ------------------------------------------------------ 设置写入
        code, body = post("/api/settings",
                          {"settings": {"min_signal": 0.33, "auto_send": True}})
        d = json.loads(body)
        ck("POST /api/settings", d["ok"] is True, body[:120])
        ck("设置已持久化到临时文件",
           os.path.exists(tmp_settings) and
           json.loads(open(tmp_settings, encoding="utf-8").read())
           .get("min_signal") == 0.33, "")

        code, body = post("/api/settings",
                          {"settings": {"llm_api_key": ""}})
        ck("空 Key 表示不修改", json.loads(body)["ok"] is True, body[:80])

        # ------------------------------------------------------ 知识库导入（离线）
        code, body = post("/api/kb/import",
                          {"name": "自检资料", "text": "", "use_llm": False})
        ck("空文本导入被拒（400）", code == 400, str(code))

        code, body = post("/api/kb/upload", {"filename": "", "data": ""})
        ck("空文件名上传被拒",
           json.loads(body)["ok"] is False, body[:100])

        code, body = post("/api/kb/delete", {"doc_id": "__none__"})
        ck("删除不存在知识返回失败",
           json.loads(body)["ok"] is False, body[:100])

        code, body = post("/api/kb/test", {"query": "", "top_k": 3})
        ck("空问题被拒（400）", code == 400, str(code))

        # ------------------------------------------------------ 体健性
        code, body = get("/api/state")
        ck("静态路由之后服务仍正常", code == 200, str(code))

    except Exception as e:
        import traceback
        traceback.print_exc()
        ck("全流程无异常", False, str(e)[:200])
    finally:
        httpd.shutdown()
        time.sleep(0.2)
        # 资源泄漏探针：所有路由都走完之后，临时库必须能被删除。
        # 有 handler 漏了 store.close() 时这里会返回 >0。
        leaked = db_handles(DB)
        ck("不泄漏数据库连接", leaked == 0,
           f"{leaked} 个文件仍被占用，疑似漏了 store.close()")
        cfg_mod.SETTINGS_FILE = orig_settings
        cfg_mod.invalidate()
        guard_mod.GUARD_FILE = orig_guard
        guard_mod.invalidate()
        # 还原用户真实护栏文件
        if backup_guard is not None:
            with open(orig_guard, "w", encoding="utf-8") as f:
                f.write(backup_guard)
        shutil.rmtree(TMP, ignore_errors=True)
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(DB + suffix)
            except OSError:
                pass

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
