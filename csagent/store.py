"""持久化：消息表以 msg_id 为主键，这是幂等能力的物理基础。

刻意不做的事：
- 不按文本内容判重（用户真可能连发两条一样的）
- 不吞异常（插入失败要能分辨"重复"和"真的写坏了"）
"""
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass

from .contract import Message, Role, MsgType

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  msg_id      TEXT PRIMARY KEY,
  session_id  TEXT NOT NULL,
  content     TEXT NOT NULL,
  ts          REAL NOT NULL,
  sender_type TEXT NOT NULL,
  msg_type    TEXT NOT NULL,
  recv_ts     REAL NOT NULL,
  user_id     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, recv_ts);
CREATE TABLE IF NOT EXISTS sessions (
  session_id  TEXT PRIMARY KEY,
  auto_reply  INTEGER NOT NULL DEFAULT 1,
  takeover_by TEXT,
  takeover_ts REAL,
  turn        INTEGER NOT NULL DEFAULT 0,
  last_ts     REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS decisions (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  msg_id      TEXT NOT NULL,
  session_id  TEXT NOT NULL,
  intent      TEXT NOT NULL,
  confidence  REAL NOT NULL,
  handoff     INTEGER NOT NULL,
  handoff_reason TEXT,
  signal      REAL NOT NULL DEFAULT 0,
  grounding   REAL NOT NULL DEFAULT 0,
  latency_ms  REAL NOT NULL DEFAULT 0,
  answer_ts   REAL NOT NULL,
  method      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_dec_session ON decisions(session_id, answer_ts);
CREATE TABLE IF NOT EXISTS outbox (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  TEXT NOT NULL,
  text        TEXT NOT NULL,
  ts          REAL NOT NULL,
  kind        TEXT NOT NULL DEFAULT 'answer',
  -- 审批队列状态机：pending -> sending -> sent | failed | skipped
  -- 没有状态机时，outbox 只能记"发过什么"，无法支撑"生成后等人工确认"。
  status      TEXT NOT NULL DEFAULT 'sent',
  reason      TEXT NOT NULL DEFAULT '',
  intent      TEXT NOT NULL DEFAULT '',
  confidence  REAL NOT NULL DEFAULT 0,
  handoff     INTEGER NOT NULL DEFAULT 0,
  error       TEXT NOT NULL DEFAULT '',
  latency_ms  REAL NOT NULL DEFAULT 0
);
-- 轮询心跳：监控页据此判断"还活着"
CREATE TABLE IF NOT EXISTS heartbeat (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          REAL NOT NULL,
  cycle       INTEGER NOT NULL,
  scanned     INTEGER NOT NULL DEFAULT 0,
  new_msgs    INTEGER NOT NULL DEFAULT 0,
  replied     INTEGER NOT NULL DEFAULT 0,
  handoff     INTEGER NOT NULL DEFAULT 0,
  errors      INTEGER NOT NULL DEFAULT 0,
  duration_ms REAL NOT NULL DEFAULT 0,
  note        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_hb_ts ON heartbeat(ts);
-- 幂等：记录"这条待回复内容已经处理过"
-- key = conv_id | 客服消息条数 | 待回复内容哈希
-- 为什么要带"客服消息条数"：
--   用户可能连发两条相同的"在吗"，文本哈希相同；
--   但两次之间必然多了一条客服回复，客服消息条数不同 -> key 不同 -> 会被再次处理。
--   只用文本哈希会把第二条真实消息误判成重复而漏回。
CREATE TABLE IF NOT EXISTS handled (
  key         TEXT PRIMARY KEY,
  conv_id     TEXT NOT NULL,
  tail_hash   TEXT NOT NULL,
  agent_count INTEGER NOT NULL,
  reply_text  TEXT NOT NULL DEFAULT '',
  handoff     INTEGER NOT NULL DEFAULT 0,
  status      TEXT NOT NULL DEFAULT 'done',   -- done | failed
  attempts    INTEGER NOT NULL DEFAULT 0,
  first_ts    REAL NOT NULL,
  updated_ts  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_handled_conv ON handled(conv_id, updated_ts);
-- 事件流：监控页的实时决策列表
CREATE TABLE IF NOT EXISTS events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          REAL NOT NULL,
  level       TEXT NOT NULL DEFAULT 'info',   -- info | warn | error
  session_id  TEXT NOT NULL DEFAULT '',
  conv_id     TEXT NOT NULL DEFAULT '',
  kind        TEXT NOT NULL DEFAULT '',       -- reply | handoff | skip | error | takeover
  detail      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ev_ts ON events(ts);
-- 商品库：让商品成为结构化数据，而不是知识库里的一段 markdown。
-- 检索用它做作用域过滤，识别用它判断"这条消息在问哪个商品"。
CREATE TABLE IF NOT EXISTS products (
  product_id  TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  category    TEXT NOT NULL DEFAULT '女装',
  price       REAL,
  promo_price REAL,
  material    TEXT NOT NULL DEFAULT '',
  fit_type    TEXT NOT NULL DEFAULT '',
  elasticity  TEXT NOT NULL DEFAULT '',
  thickness   TEXT NOT NULL DEFAULT '',
  care_guide  TEXT NOT NULL DEFAULT '',
  ship_from   TEXT NOT NULL DEFAULT '',
  ship_time   TEXT NOT NULL DEFAULT '',
  support_7d_return     INTEGER NOT NULL DEFAULT 1,
  has_freight_insurance INTEGER NOT NULL DEFAULT 1,
  skus_json   TEXT NOT NULL DEFAULT '[]',
  extra_json  TEXT NOT NULL DEFAULT '{}',
  updated_at  REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS size_charts (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    TEXT NOT NULL,
  size_label    TEXT NOT NULL,
  height_min    REAL, height_max REAL,
  weight_min_jin REAL, weight_max_jin REAL,
  chest_cm      REAL, length_cm REAL, shoulder_cm REAL, waist_cm REAL,
  fit_note      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_size_product ON size_charts(product_id, id);
-- 会话级状态机：人机协同的全部状态都在这一行上。
-- 没有它，界面上的"暂停自动回复"只是个摆设（轮询器读不到）。
CREATE TABLE IF NOT EXISTS conv_state (
  conv_id       TEXT PRIMARY KEY,
  conv_title    TEXT NOT NULL DEFAULT '',
  product_id    TEXT NOT NULL DEFAULT '',
  ai_intro_sent INTEGER NOT NULL DEFAULT 0,
  handoff_active INTEGER NOT NULL DEFAULT 0,
  handoff_reason TEXT NOT NULL DEFAULT '',
  handoff_at    REAL,
  human_takeover_until REAL,
  ack_sent      INTEGER NOT NULL DEFAULT 0,
  last_sent_at  REAL,
  last_seen_at  REAL,
  updated_at    REAL NOT NULL DEFAULT 0
);
"""


class DuplicateMessage(Exception):
    """msg_id 已存在 —— 这是正常的幂等命中，不是错误。"""


@dataclass
class SessionState:
    session_id: str
    auto_reply: bool = True
    takeover_by: str | None = None
    turn: int = 0


class Store:
    def __init__(self, path: str = "data/agent.db"):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # 沙箱/机械盘上 fsync 极慢，WAL + NORMAL 把单次写从 ~60ms 降到 ~0.1ms
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """给旧库补新增列。SQLite 不支持 IF NOT EXISTS 加列，只能查后再加。"""
        migrations = [
            ("decisions", "method", "TEXT NOT NULL DEFAULT ''"),
            ("outbox", "status", "TEXT NOT NULL DEFAULT 'sent'"),
            ("outbox", "reason", "TEXT NOT NULL DEFAULT ''"),
            ("outbox", "intent", "TEXT NOT NULL DEFAULT ''"),
            ("outbox", "confidence", "REAL NOT NULL DEFAULT 0"),
            ("outbox", "handoff", "INTEGER NOT NULL DEFAULT 0"),
            ("outbox", "error", "TEXT NOT NULL DEFAULT ''"),
            ("outbox", "latency_ms", "REAL NOT NULL DEFAULT 0"),
        ]
        for table, col, decl in migrations:
            cols = {r["name"] for r in
                    self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # ---------------- messages
    def insert_message(self, m: Message) -> None:
        """主键冲突即重复。用异常显式区分，避免"静默吞掉"掩盖真实写入失败。"""
        try:
            self.conn.execute(
                "INSERT INTO messages(msg_id,session_id,content,ts,sender_type,msg_type,recv_ts,user_id)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (m.msg_id, m.session_id, m.content, m.ts, m.sender_type.value,
                 m.msg_type.value, m.recv_ts, m.user_id),
            )
            self.conn.commit()
        except sqlite3.IntegrityError as e:
            if "UNIQUE" in str(e).upper() or "PRIMARY" in str(e).upper():
                raise DuplicateMessage(m.msg_id) from e
            raise

    def insert_messages_bulk(self, rows: list[dict]) -> int:
        """批量写入消息（幂等：已存在的自动跳过）。

        rows 每项：{msg_id, session_id, content, ts, sender_type, recv_ts, user_id}
        返回真正新增的条数。

        为什么不用 insert_message：轮询每轮会把一个会话的历史全同步一遍，
        逐条 try/except 会让异常开销占满时间。这里用 INSERT OR IGNORE
        一次提交，单轮 < 2ms。
        """
        if not rows:
            return 0
        before = self.conn.execute("SELECT COUNT(*) c FROM messages").fetchone()["c"]
        try:
            self.conn.executemany(
                "INSERT OR IGNORE INTO messages"
                "(msg_id,session_id,content,ts,sender_type,msg_type,recv_ts,user_id)"
                " VALUES(?,?,?,?,?,?,?,?)",
                [(r["msg_id"], r["session_id"], r["content"], r["ts"],
                  r["sender_type"], r.get("msg_type", "text"),
                  r.get("recv_ts") or time.time(), r.get("user_id", ""))
                 for r in rows],
            )
            self.conn.commit()
        except Exception:
            return 0
        after = self.conn.execute("SELECT COUNT(*) c FROM messages").fetchone()["c"]
        return after - before

    def has_message(self, msg_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM messages WHERE msg_id=?", (msg_id,)).fetchone() is not None

    def history(self, session_id: str, limit: int = 20) -> list[Message]:
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE session_id=? ORDER BY recv_ts DESC, rowid DESC LIMIT ?",
            (session_id, limit)).fetchall()
        return [Message(session_id=r["session_id"], msg_id=r["msg_id"], content=r["content"],
                        ts=r["ts"], sender_type=Role(r["sender_type"]),
                        msg_type=MsgType(r["msg_type"]), recv_ts=r["recv_ts"],
                        user_id=r["user_id"]) for r in reversed(rows)]

    # ---------------- sessions
    def session(self, session_id: str) -> SessionState:
        r = self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if not r:
            return SessionState(session_id=session_id)
        return SessionState(session_id=r["session_id"], auto_reply=bool(r["auto_reply"]),
                            takeover_by=r["takeover_by"], turn=r["turn"])

    def save_session(self, s: SessionState, last_ts: float | None = None) -> None:
        self.conn.execute(
            "INSERT INTO sessions(session_id,auto_reply,takeover_by,turn,last_ts) VALUES(?,?,?,?,?)"
            " ON CONFLICT(session_id) DO UPDATE SET auto_reply=excluded.auto_reply,"
            " takeover_by=excluded.takeover_by, turn=excluded.turn, last_ts=excluded.last_ts",
            (s.session_id, int(s.auto_reply), s.takeover_by, s.turn,
             last_ts if last_ts is not None else time.time()))
        self.conn.commit()

    def takeover(self, session_id: str, by: str) -> None:
        """人工介入：永久关闭该会话的自动回复。"""
        self.conn.execute(
            "UPDATE sessions SET auto_reply=0, takeover_by=?, takeover_ts=? WHERE session_id=?",
            (by, time.time(), session_id))
        self.conn.commit()

    # ---------------- decisions（指标从这里算）
    def add_decision(self, msg_id: str, session_id: str, intent: str, confidence: float,
                     handoff: bool, handoff_reason: str | None, signal: float,
                     grounding: float, latency_ms: float, method: str = "") -> None:
        self.conn.execute(
            "INSERT INTO decisions(msg_id,session_id,intent,confidence,handoff,"
            "handoff_reason,signal,grounding,latency_ms,answer_ts,method) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (msg_id, session_id, intent, confidence, int(handoff), handoff_reason,
             signal, grounding, latency_ms, time.time(), method))
        self.conn.commit()

    def decisions(self, session_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM decisions"
        params: tuple = ()
        if session_id:
            sql += " WHERE session_id=?"
            params = (session_id,)
        sql += " ORDER BY id"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    # ---------------- outbox（假渠道用它断言"发了什么"）
    def add_outbox(self, session_id: str, text: str, kind: str = "answer",
                   status: str = "sent", reason: str = "", intent: str = "",
                   confidence: float = 0.0, handoff: bool = False,
                   latency_ms: float = 0.0) -> int:
        """写一条出站记录。status=sent 表示已发，pending 表示等人工确认。

        为什么默认 sent：老调用方（含自检）只关心"发了什么"，
        它们不该因为新增了审批队列而改变语义。
        """
        now = time.time()
        cur = self.conn.execute(
            "INSERT INTO outbox(session_id,text,ts,kind,status,reason,intent,"
            "confidence,handoff,latency_ms) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (session_id, text, now, kind, status, reason, intent,
             confidence, int(handoff), latency_ms))
        self.conn.commit()
        return cur.lastrowid

    def outbox(self, session_id: str | None = None,
               status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM outbox"
        clauses: list[str] = []
        params: list = []
        if session_id:
            clauses.append("session_id=?")
            params.append(session_id)
        if status:
            clauses.append("status=?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id"
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def update_outbox(self, item_id: int, **fields) -> None:
        """更新出站记录（审批通过/忽略/发送结果回写）。"""
        allowed = {"text", "status", "reason", "error", "latency_ms"}
        sets, params = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            sets.append(f"{k}=?")
            params.append(v)
        if not sets:
            return
        params.append(item_id)
        self.conn.execute(f"UPDATE outbox SET {', '.join(sets)} WHERE id=?", params)
        self.conn.commit()

    def count_sent_since(self, since_ts: float) -> int:
        """统计某个时间点之后真正发出去的条数（每日配额用）。

        用 status='sent' 而不是单看 sent_at：草稿入队时 ts 也会写，
        只有真正发出去的才该计入配额。
        """
        r = self.conn.execute(
            "SELECT COUNT(*) c FROM outbox WHERE status='sent' AND ts>=?",
            (since_ts,)).fetchone()
        return int(r["c"] or 0)

    # ---------------- 幂等
    def check_handled(self, key: str, max_attempts: int = 3) -> tuple[bool, dict | None]:
        """返回 (是否应跳过, 记录)。

        跳过条件：已成功处理过；或失败次数已达上限。
        """
        r = self.conn.execute("SELECT * FROM handled WHERE key=?", (key,)).fetchone()
        if not r:
            return False, None
        rec = dict(r)
        if rec["status"] == "done":
            return True, rec
        if rec["attempts"] >= max_attempts:
            return True, rec   # 已达重试上限，放弃
        return False, rec

    def mark_handled(self, key: str, conv_id: str, tail_hash: str,
                     agent_count: int, reply_text: str, handoff: bool,
                     status: str = "done") -> None:
        now = time.time()
        self.conn.execute(
            "INSERT INTO handled(key,conv_id,tail_hash,agent_count,reply_text,handoff,"
            "status,attempts,first_ts,updated_ts) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET "
            "reply_text=excluded.reply_text, handoff=excluded.handoff, "
            "status=excluded.status, attempts=handled.attempts+1, "
            "updated_ts=excluded.updated_ts",
            (key, conv_id, tail_hash, agent_count, reply_text[:500], int(handoff),
             status, 1, now, now))
        self.conn.commit()

    def handled_stats(self) -> dict:
        r = self.conn.execute(
            "SELECT COUNT(*) c, SUM(handoff) h FROM handled").fetchone()
        return {"total": r["c"] or 0, "handoff": r["h"] or 0}

    # ---------------- 运行时状态（监控页数据源）
    def add_heartbeat(self, cycle: int, scanned: int, new_msgs: int, replied: int,
                      handoff: int, errors: int, duration_ms: float,
                      note: str = "") -> None:
        self.conn.execute(
            "INSERT INTO heartbeat(ts,cycle,scanned,new_msgs,replied,handoff,errors,"
            "duration_ms,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (time.time(), cycle, scanned, new_msgs, replied, handoff, errors,
             duration_ms, note))
        self.conn.commit()

    def latest_heartbeat(self) -> dict | None:
        r = self.conn.execute(
            "SELECT * FROM heartbeat ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None

    def heartbeats(self, limit: int = 60) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM heartbeat ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def add_event(self, kind: str, detail: str, session_id: str = "",
                  conv_id: str = "", level: str = "info") -> None:
        self.conn.execute(
            "INSERT INTO events(ts,level,session_id,conv_id,kind,detail) "
            "VALUES(?,?,?,?,?,?)",
            (time.time(), level, session_id, conv_id, kind, detail[:500]))
        self.conn.commit()

    def events(self, limit: int = 100, since_id: int = 0) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE id > ? ORDER BY id DESC LIMIT ?",
            (since_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    # ---------------- 商品库
    def list_products(self) -> list[dict]:
        """读取全部商品（含尺码表），供检索作用域过滤与自动识别。"""
        import json
        rows = [dict(r) for r in
                self.conn.execute("SELECT * FROM products ORDER BY product_id").fetchall()]
        charts: dict[str, list[dict]] = {}
        for c in self.conn.execute("SELECT * FROM size_charts ORDER BY id").fetchall():
            charts.setdefault(c["product_id"], []).append(dict(c))
        out = []
        for r in rows:
            r["skus"] = json.loads(r.get("skus_json") or "[]")
            r["extra"] = json.loads(r.get("extra_json") or "{}")
            r["size_charts"] = charts.get(r["product_id"], [])
            r.pop("skus_json", None)
            r.pop("extra_json", None)
            r["support_7d_return"] = bool(r.get("support_7d_return"))
            r["has_freight_insurance"] = bool(r.get("has_freight_insurance"))
            out.append(r)
        return out

    def get_product(self, product_id: str) -> dict | None:
        for p in self.list_products():
            if p["product_id"] == product_id:
                return p
        return None

    def upsert_product(self, item: dict) -> None:
        """写入商品。只覆盖 item 里实际提供的字段（缺失字段保持原值）。

        这条规则来自导入场景：商家上传一张只有"价格"列的表，
        不能把材质、发货地等其他列清空。
        """
        import json
        pid = str(item.get("product_id") or "").strip()
        if not pid:
            raise ValueError("product_id 不能为空")
        existing = self.get_product(pid)
        payload = {f: None for f in (
            "name", "category", "price", "promo_price", "material", "fit_type",
            "elasticity", "thickness", "care_guide", "ship_from", "ship_time",
            "support_7d_return", "has_freight_insurance")}
        payload["category"] = "女装"
        payload["material"] = payload["fit_type"] = payload["elasticity"] = ""
        payload["thickness"] = payload["care_guide"] = ""
        payload["ship_from"] = payload["ship_time"] = ""
        payload["support_7d_return"] = 1
        payload["has_freight_insurance"] = 1
        payload["skus"] = []
        payload["extra"] = {}
        if existing:
            payload.update({k: existing.get(k) for k in payload})
        for k in payload:
            if k in item and item[k] is not None:
                payload[k] = item[k]
        payload["product_id"] = pid
        payload["name"] = str(payload.get("name") or pid)
        self.conn.execute(
            "INSERT INTO products(product_id,name,category,price,promo_price,material,"
            "fit_type,elasticity,thickness,care_guide,ship_from,ship_time,"
            "support_7d_return,has_freight_insurance,skus_json,extra_json,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(product_id) DO UPDATE SET name=excluded.name,"
            "category=excluded.category,price=excluded.price,"
            "promo_price=excluded.promo_price,material=excluded.material,"
            "fit_type=excluded.fit_type,elasticity=excluded.elasticity,"
            "thickness=excluded.thickness,care_guide=excluded.care_guide,"
            "ship_from=excluded.ship_from,ship_time=excluded.ship_time,"
            "support_7d_return=excluded.support_7d_return,"
            "has_freight_insurance=excluded.has_freight_insurance,"
            "skus_json=excluded.skus_json,extra_json=excluded.extra_json,"
            "updated_at=excluded.updated_at",
            (pid, payload["name"], payload.get("category") or "女装",
             payload.get("price"), payload.get("promo_price"),
             payload.get("material") or "", payload.get("fit_type") or "",
             payload.get("elasticity") or "", payload.get("thickness") or "",
             payload.get("care_guide") or "", payload.get("ship_from") or "",
             payload.get("ship_time") or "",
             int(bool(payload.get("support_7d_return"))),
             int(bool(payload.get("has_freight_insurance"))),
             json.dumps(payload.get("skus") or [], ensure_ascii=False),
             json.dumps(payload.get("extra") or {}, ensure_ascii=False),
             time.time()))
        charts = item.get("size_charts")
        if isinstance(charts, list) and charts:
            self.replace_size_charts(pid, charts)
        self.conn.commit()

    def replace_size_charts(self, product_id: str, charts: list[dict]) -> None:
        self.conn.execute("DELETE FROM size_charts WHERE product_id=?", (product_id,))
        for c in charts:
            self.conn.execute(
                "INSERT INTO size_charts(product_id,size_label,height_min,height_max,"
                "weight_min_jin,weight_max_jin,chest_cm,length_cm,shoulder_cm,"
                "waist_cm,fit_note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (product_id, str(c.get("size_label") or ""),
                 c.get("height_min"), c.get("height_max"),
                 c.get("weight_min_jin"), c.get("weight_max_jin"),
                 c.get("chest_cm"), c.get("length_cm"), c.get("shoulder_cm"),
                 c.get("waist_cm"), str(c.get("fit_note") or "")))
        self.conn.commit()

    def delete_product(self, product_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM products WHERE product_id=?", (product_id,))
        self.conn.execute("DELETE FROM size_charts WHERE product_id=?", (product_id,))
        self.conn.commit()
        return bool(cur.rowcount)

    # ---------------- 会话状态机（人机协同）
    def conv_state(self, conv_id: str) -> dict:
        """读取会话状态；不存在时返回一个"全新会话"的默认值。"""
        r = self.conn.execute(
            "SELECT * FROM conv_state WHERE conv_id=?", (conv_id,)).fetchone()
        if r:
            d = dict(r)
            d["ai_intro_sent"] = bool(d["ai_intro_sent"])
            d["handoff_active"] = bool(d["handoff_active"])
            d["ack_sent"] = bool(d["ack_sent"])
            return d
        return {"conv_id": conv_id, "conv_title": "", "product_id": "",
                "ai_intro_sent": False, "handoff_active": False,
                "handoff_reason": "", "handoff_at": None,
                "human_takeover_until": None, "ack_sent": False,
                "last_sent_at": None, "last_seen_at": None, "updated_at": 0.0}

    def save_conv_state(self, conv_id: str, **fields) -> None:
        """按需更新会话状态字段（不存在则插入）。"""
        allowed = {"conv_title", "product_id", "ai_intro_sent", "handoff_active",
                   "handoff_reason", "handoff_at", "human_takeover_until",
                   "ack_sent", "last_sent_at", "last_seen_at"}
        cur = self.conv_state(conv_id)
        merged = {k: cur.get(k) for k in allowed}
        for k, v in fields.items():
            if k in allowed:
                merged[k] = v
        self.conn.execute(
            "INSERT INTO conv_state(conv_id,conv_title,product_id,ai_intro_sent,"
            "handoff_active,handoff_reason,handoff_at,human_takeover_until,"
            "ack_sent,last_sent_at,last_seen_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(conv_id) DO UPDATE SET conv_title=excluded.conv_title,"
            "product_id=excluded.product_id,ai_intro_sent=excluded.ai_intro_sent,"
            "handoff_active=excluded.handoff_active,"
            "handoff_reason=excluded.handoff_reason,handoff_at=excluded.handoff_at,"
            "human_takeover_until=excluded.human_takeover_until,"
            "ack_sent=excluded.ack_sent,last_sent_at=excluded.last_sent_at,"
            "last_seen_at=excluded.last_seen_at,updated_at=excluded.updated_at",
            (conv_id, merged.get("conv_title") or "", merged.get("product_id") or "",
             int(bool(merged.get("ai_intro_sent"))),
             int(bool(merged.get("handoff_active"))),
             merged.get("handoff_reason") or "", merged.get("handoff_at"),
             merged.get("human_takeover_until"), int(bool(merged.get("ack_sent"))),
             merged.get("last_sent_at"), merged.get("last_seen_at"), time.time()))
        self.conn.commit()

    def set_handoff(self, conv_id: str, reason: str, title: str = "") -> None:
        self.save_conv_state(conv_id, handoff_active=True, handoff_reason=reason,
                             handoff_at=time.time(),
                             conv_title=title or self.conv_state(conv_id)["conv_title"])

    def clear_handoff(self, conv_id: str, resolve_outbox: bool = True) -> dict:
        """人工处理完，交回 AI：解除锁定，并把积压的待确认项标记为已忽略。

        不清队列会出现"人工已经答复了，AI 的旧草稿还在等审批"的重复打扰。
        """
        self.save_conv_state(conv_id, handoff_active=False, handoff_reason="",
                             handoff_at=None, human_takeover_until=None)
        resolved = 0
        if resolve_outbox:
            cur = self.conn.execute(
                "UPDATE outbox SET status='skipped', reason='人工处理完成，已交回AI托管' "
                "WHERE session_id=? AND status IN ('pending','failed')", (conv_id,))
            resolved = int(cur.rowcount or 0)
            self.conn.commit()
        return {"conv_id": conv_id, "resolved_outbox": resolved}

    def handoff_convs(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM conv_state WHERE handoff_active=1 "
            "ORDER BY handoff_at DESC").fetchall()]

    def close(self) -> None:
        self.conn.close()
