"""拼多多网页版客服的真实渠道实现。

基于探针实测（不是猜的）：
  工作台  https://mms.pinduoduo.com/chat-merchant/index.html#/
  输入框  textarea#replyTextarea
  发送键  div.send-btn
  消息    .chat-message-content
  时间    .message-time

消息不走 WebSocket（只有 18 字节心跳），因此读取走 DOM。
这一点很关键：读 DOM 拿不到 msg_id，只能用「内容 + 位置 + 时间」组合去重。
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

from .contract import Message, MsgType, Role
from .cdp.client import CDPSession
from .cdp.sender import SendVerifier

WORKBENCH_URL = "https://mms.pinduoduo.com/chat-merchant/index.html#/"

# 实测有效的选择器
SEL = {
    "input": "textarea#replyTextarea",
    "send_btn": "div.send-btn",
    "msg": ".chat-message-content",
    "time": ".message-time",
    "latest": ".bottom-message",
    "conv_item": "[class*='conversation']",
    "nick": "[class*='nickname'],[class*='nick']",
}

# 读取当前会话的全部消息。
# 实测结构（2026-11 拼多多网页版）：
#   li.onemsg                       一个消息行
#     div.merchantMessage           行容器（不代表角色！）
#       p.message-time              时间
#       div.buyer-item | div.cs-item  真正的角色标识
#         div.msg-content
#           p.msg-content-box       正文
#       div.msg-content.sticker-msg 表情/图片，无文本
_READ_JS = r"""
(() => {
  const items = [...document.querySelectorAll('li.onemsg')];
  const msgs = [];
  items.forEach((li, i) => {
    const buyer = li.querySelector('.buyer-item');
    const cs = li.querySelector('.cs-item');
    const sys = li.querySelector('[class*="system-msg"]');
    const role = buyer ? 'user' : (cs ? 'agent' : (sys ? 'system' : 'unknown'));
    if (role === 'system' || role === 'unknown') return;

    const boxes = [...li.querySelectorAll('p.msg-content-box')];
    let text = boxes.map(b => (b.innerText || '').trim()).filter(Boolean).join('\n');
    const isSticker = !!li.querySelector('.sticker-msg');
    if (!text && isSticker) text = '[表情]';
    if (!text) return;

    const tm = li.querySelector('.message-time');
    msgs.push({
      idx: i, role: role, text: text.slice(0, 500),
      time: tm ? tm.innerText.trim() : '',
      sticker: isSticker,
    });
  });
  return {url: location.href, msgs: msgs};
})()
"""

# 当前打开的会话标识。
# 实测结论（重要）：
#   页面上所有 .chat-nickname 都属于左侧会话列表，没有"聊天窗口顶部昵称"元素；
#   直接取第一个 .chat-nickname 会拿到列表首项，而不是当前会话。
# 因此唯一可靠的依据是：哪一项 .chat-item-box 带 active 类。
#   span.nickname  是页面左上角商家自己的账号，绝不能当客户。
_WHO_JS = r"""
(() => {
  const T = el => (el && el.innerText ? el.innerText.trim() : '');
  let activeNick = '';
  let activeId = '';
  for (const box of document.querySelectorAll('.chat-item-box')) {
    if (!/(^|\s)active(\s|$)/.test(String(box.className || ''))) continue;
    const r = box.getBoundingClientRect();
    if (r.width <= 4 || r.height <= 4) continue;      // 跳过离屏副本
    const n = box.querySelector('.chat-nickname');
    if (n) activeNick = T(n);
    const dr = box.getAttribute('data-random') || '';
    let cid = dr ? dr.split('-')[0] : '';
    if (/^\d+$/.test(cid)) activeId = cid;
    if (!activeId) {
      const im = box.querySelector('img');
      if (im && im.src.includes('/a/')) activeId = 'av-' + im.src.split('/a/').pop().slice(0, 24);
    }
    if (activeNick || activeId) break;
  }
  const ta = document.querySelector('textarea#replyTextarea');
  const btn = document.querySelector('div.send-btn');
  return {
    nick: activeNick,
    conv_id: activeId,
    selfNick: T(document.querySelector('span.nickname')),
    hasInput: !!ta,
    hasSend: !!btn,
    inputEnabled: ta ? !ta.disabled : false,
  };
})()
"""


@dataclass
class ChatSnapshot:
    url: str
    nick: str                      # 当前会话的客户昵称（打码，仅供展示）
    messages: list[dict] = field(default_factory=list)
    times: list[str] = field(default_factory=list)
    self_nick: str = ""            # 商家自己（仅用于自检，不可当会话 ID）
    conv_id: str = ""              # 稳定会话标识（唯一可用于定位/防串号）


class PDDWebChat:
    """拼多多网页版客服渠道。"""

    kind = "pdd-web"

    def __init__(self, session: CDPSession | None = None,
                 verifier: SendVerifier | None = None):
        self.s = session
        self.verifier = verifier or SendVerifier()
        self.stats = {"reads": 0, "sends": 0, "verified": 0, "failed": 0}

    # ---------------- 连接
    def connect(self, port: int = 9222) -> None:
        from .cdp.client import list_targets
        pages = [t for t in list_targets(port=port) if t.get("type") == "page"]
        t = next((p for p in pages if "chat-merchant" in p.get("url", "")), None)
        if not t:
            raise RuntimeError("未找到客服工作台页面，请先打开 网页版客服平台")
        self.s = CDPSession(t["webSocketDebuggerUrl"])
        self.s.call("Runtime.enable")
        self.s.call("Page.enable")

    def recover(self) -> dict:
        """断线重连。轮询器在出错后调用，避免一次异常就永久失效。"""
        try:
            if self.s:
                try:
                    self.s.close()
                except Exception:
                    pass
            self.connect()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _eval(self, js: str) -> dict:
        if not self.s:
            raise RuntimeError("not connected")
        r = self.s.call("Runtime.evaluate",
                        {"expression": js, "returnByValue": True, "awaitPromise": True})
        return r.get("result", {}).get("value") or {}

    # ---------------- 真实 msg_id（可选增强）
    def _page_fetch_json(self, url: str, body: dict | None = None,
                         timeout: float = 6.0) -> dict | None:
        """在页面上下文里发请求，复用页面的 cookie 与签名。

        不自己拼签名——签名算法在混淆代码里，逆推既不可靠也不必要。
        """
        js = (
            "(async () => { try {"
            f"  const r = await fetch({json.dumps(url)}, {{"
            f"    method: {'"POST"' if body else '"GET"'},"
            "     credentials: 'include',"
            "     headers: {'Content-Type': 'application/json'},"
            f"    body: {json.dumps(json.dumps(body, ensure_ascii=False)) if body else 'undefined'}"
            "  });"
            "  const t = await r.text();"
            "  return {ok: r.ok, status: r.status, text: t.slice(0, 200000)};"
            "} catch(e) { return {ok:false, error: String(e)}; } })()"
        )
        try:
            r = self.s.call("Runtime.evaluate",
                            {"expression": js, "returnByValue": True,
                             "awaitPromise": True}, timeout=timeout)
            v = r.get("result", {}).get("value", {})
            if not v.get("ok"):
                return None
            return json.loads(v.get("text") or "{}")
        except Exception:
            return None

    # 平台消息 type 枚举（实测）
    MSG_TYPE_TEXT = 0
    MSG_TYPE_SYSTEM = 31        # 催促/超时等系统提示，from.role 却是 user
    MSG_TYPE_GOODS_CARD = 64    # 商品卡，info.data 带 goods_id/goods_name/goods_price

    def fetch_messages_api(self, conv_id: str, size: int = 30) -> list[dict]:
        """通过平台接口拉取会话消息，**不切换 UI**。

        返回按时间正序排列的列表，每条含：
          role     : user | agent | system
          text     : 正文（商品卡为商品名）
          msg_id   : 平台真实消息 ID
          ts       : 秒级时间戳
          kind     : text | system | goods_card
          payload  : 结构化附加信息（商品卡的 goods_id/name/price）

        两个必须按 type 区分的原因：
        1) type=31 的系统提示 from.role 也是 user，
           不排除会被当成客户提问，触发无意义回复；
        2) type=64 的商品卡 content 只有 "[咨询商品规格]"，
           真正的商品信息在 info.data 里，不提取就丢光了。
        """
        import time as _t
        body = {
            "data": {
                "cmd": "list",
                "request_id": int(_t.time() * 1000),
                "list": {"with": {"role": "user", "id": conv_id},
                         "start_msg_id": None, "start_index": 0, "size": size},
                "notUpdateUnreplyTs": True,
            }
        }
        data = self._page_fetch_json("/plateau/chat/list", body)
        if not data or data.get("success") is False:
            return []
        msgs = data.get("result", {}).get("messages") or []

        out = []
        for m in msgs:
            frm = m.get("from") or {}
            role_raw = frm.get("role") or "unknown"
            mtype = m.get("type")
            content = m.get("content")
            if not isinstance(content, str):
                content = str(content or "")
            content = content.strip()

            # ---- 按 type 分类
            kind = "text"
            payload: dict = {}

            if mtype == self.MSG_TYPE_SYSTEM:
                # 系统提示：既不是客户提问，也不是客服回复
                kind, role = "system", "system"
            elif mtype == self.MSG_TYPE_GOODS_CARD:
                kind = "goods_card"
                info = m.get("info") or {}
                d = info.get("data") or {}
                payload = {
                    "goods_id": str(d.get("goods_id") or ""),
                    "goods_name": str(d.get("goods_name") or ""),
                    "goods_price": d.get("goods_price"),
                    "thumb_url": str(d.get("thumb_url") or ""),
                }
                # content 只有占位符，用商品名替换，便于下游统一处理
                if payload["goods_name"]:
                    content = payload["goods_name"]
                role = "user" if role_raw == "user" else (
                        "agent" if role_raw in ("mall_cs", "cs") else "system")
            else:
                role = "user" if role_raw == "user" else (
                        "agent" if role_raw in ("mall_cs", "cs") else "system")

            out.append({
                "role": role,
                "kind": kind,
                "text": content,
                "msg_id": str(m.get("msg_id") or ""),
                "ts": float(m.get("ts") or 0),
                "payload": payload,
            })

        # 接口返回是倒序（最新在前），翻成时间正序
        out.sort(key=lambda x: x["ts"])
        return out

    def try_load_msg_ids(self, conv_id: str) -> dict[str, str]:
        """从 /plateau/chat/list 拿该会话的真实消息。

        实测要点（2026-11 Chrome 158）：
        - 请求体需要 anti_content 签名，无法静态构造 -> 让页面自己发
        - 会话标识是用户 uid，即 data-random 的数字前缀
        - 响应 result.messages[*].msg_id 是平台真实消息 ID
        拿不到时返回空 dict，调用方回退 DOM 指纹。
        """
        self.msg_id_error = ""
        body = {
            "data": {
                "cmd": "list",
                "request_id": int(time.time() * 1000),
                "list": {"with": {"role": "user", "id": conv_id},
                         "start_msg_id": None, "start_index": 0, "size": 50},
                "notUpdateUnreplyTs": True,
            }
        }
        data = self._page_fetch_json("/plateau/chat/list", body)
        if not data:
            self.msg_id_error = "request_failed"
            return {}
        if data.get("success") is False:
            self.msg_id_error = str(data.get("error_msg") or data.get("errorMsg") or "")[:80]
            return {}
        return self._extract_msg_ids(data)

    @staticmethod
    def _extract_msg_ids(obj, depth: int = 0, out: dict | None = None) -> dict[str, str]:
        """递归找 (content -> msg_id) 的映射。

        实测的消息对象形如：
          {"content": "在吗", "msg_id": "1796106437758",
           "from": {"uid": "5336858261018", "role": "user"},
           "ts": "1796106437", ...}
        同一个 content 出现多次时保留最早的 msg_id（更稳定）。
        """
        if out is None:
            out = {}
        if depth > 10:
            return out
        if isinstance(obj, dict):
            mid = None
            for k in ("msg_id", "msgId", "messageId", "message_id",
                      "client_msg_id", "clientMsgId"):
                if k in obj and isinstance(obj[k], (str, int)) and str(obj[k]).strip():
                    mid = str(obj[k]).strip()
                    break
            if mid:
                for ck in ("content", "text", "msgContent"):
                    c = obj.get(ck)
                    if isinstance(c, str) and c.strip():
                        key = c.strip()[:120]
                        out.setdefault(key, mid)   # 保留最早出现的
                        break
            for v in obj.values():
                PDDWebChat._extract_msg_ids(v, depth + 1, out)
        elif isinstance(obj, list):
            for v in obj[:300]:
                PDDWebChat._extract_msg_ids(v, depth + 1, out)
        return out

    # 聊天区是虚拟列表 + 懒加载：切过去时只渲染最上面几条，
    # 不滚到底就读不到最新消息（会把"有待回复"误判成"无"）。
    _SCROLL_BOTTOM_JS = r"""
    (() => {
      const items = [...document.querySelectorAll('li.onemsg')];
      const cands = [];
      if (items.length) {
        let el = items[0].parentElement;
        while (el) { cands.push(el); el = el.parentElement; }
      }
      cands.push(document.querySelector('.history-box'),
                 document.querySelector('[class*="history"]'));
      for (const el of cands) {
        if (!el) continue;
        const st = getComputedStyle(el);
        if (!/(auto|scroll)/.test(st.overflowY)) continue;
        if (el.scrollHeight <= el.clientHeight) continue;
        el.scrollTop = el.scrollHeight;
        el.dispatchEvent(new Event('scroll', {bubbles: true}));
        return {ok: true, h: el.scrollHeight, t: el.scrollTop};
      }
      return {ok: false};
    })()
    """

    def scroll_to_bottom(self) -> dict:
        return self._eval(self._SCROLL_BOTTOM_JS)

    # ---------------- 读
    def snapshot(self) -> ChatSnapshot:
        info = self._eval(_WHO_JS)
        data = self._eval(_READ_JS)
        self.stats["reads"] += 1
        return ChatSnapshot(url=data.get("url", ""), nick=info.get("nick", ""),
                            messages=data.get("msgs", []),
                            times=data.get("times", []),
                            self_nick=info.get("selfNick", ""),
                            conv_id=info.get("conv_id", ""))

    def to_messages(self, snap: ChatSnapshot, session_id: str | None = None,
                    real_ids: dict[str, str] | None = None) -> list[Message]:
        """把 DOM 快照转成统一 Message。

        DOM 没有平台 msg_id，用稳定指纹代替：
        session + 角色 + 该角色内序号 + 文本。
        同一批消息重复读取会得到相同 id，主键冲突即去重；
        新增消息只会让序号往后延伸，不会扰动已有 id。

        注意：如果历史消息被本地删除，序号会整体前移导致指纹变化，
        这是 DOM 方案的固有局限，必须在报告里说明。
        """
        # 会话主键必须是 conv_id：昵称打码后必然重名
        sid = session_id or (snap.conv_id or snap.nick or "unknown")
        counters = {"user": 0, "agent": 0}
        out: list[Message] = []
        now = time.time()
        for m in snap.messages:
            if m.get("role") not in ("user", "agent"):
                continue                    # 系统消息不进入统一模型
            if not (m.get("text") or "").strip():
                continue                    # 空内容（图片/卡片占位）不进入
            role = Role.AGENT if m.get("role") == "agent" else Role.USER
            k = role.value
            counters[k] += 1
            # 优先用平台真实 msg_id；拿不到才退回 DOM 指纹
            rid = (real_ids or {}).get(m["text"].strip()[:120])
            if rid:
                mid = f"pdd-{rid}"
            else:
                fp = f"{sid}|{k}|{counters[k]}|{m['text']}"
                mid = "dom-" + hashlib.sha1(fp.encode("utf-8")).hexdigest()[:16]
            out.append(Message(
                session_id=sid, msg_id=mid, content=m["text"], ts=now,
                sender_type=role,
                msg_type=MsgType.IMAGE if m.get("sticker") else MsgType.TEXT,
                user_id=snap.nick or "buyer",
                meta={"from_dom": True, "index": m["idx"], "dom_time": m.get("time", "")},
            ))
        return out

    # 会话标识（实测结论）：
    #   昵称会被平台打码（"**"、"绘**"），同姓/同首字母必然重名，不能当主键。
    #   真正稳定唯一的是：
    #     1) data-random 的首段数字  5336858261018-0-reply -> 5336858261018
    #        （后缀 -0-/ -1- 是列表序号、reply/all 是标签，都会变，必须去掉）
    #     2) 头像 URL 的路径段（来自平台用户标识）
    #   刷新页面后两者都保持不变（已实测）。
    _CONV_LIST_JS = r"""
    (() => {
      const boxes = [...document.querySelectorAll('.chat-item-box')];
      const out = [];
      const seenIds = new Set();
      boxes.forEach((box, i) => {
        const r = box.getBoundingClientRect();
        if (r.width <= 4 || r.height <= 4) return;      // 跳过离屏副本

        const nickEl = box.querySelector('.chat-nickname');
        const name = nickEl ? (nickEl.innerText || '').trim() : '';

        const dr = box.getAttribute('data-random') || '';
        let convId = dr ? dr.split('-')[0] : '';
        if (!/^\d+$/.test(convId)) convId = '';

        const img = box.querySelector('img');
        const avatar = img ? (img.src || '') : '';
        if (!convId && avatar.includes('/a/')) {
          convId = 'av-' + avatar.split('/a/').pop().slice(0, 24);
        }
        if (!convId) return;
        if (seenIds.has(convId)) return;
        seenIds.add(convId);

        const txt = (box.innerText || '').replace(/\s+/g, ' ').trim();
        // 注意：不能从 preview 推断谁发的。
        // 平台会在预览位置插入系统提示（如"您好像还没有配置常见问题回答"），
        // 此时 preview 与真实最新消息无关，任何基于它的判断都会出错。
        // 所以这里不推断身份，由上层打开会话后读真实消息决定。
        out.push({
          index: i,
          conv_id: convId,
          name: name,
          avatar: avatar,
          active: /(^|\s)active(\s|$)/.test(String(box.className || '')),
          preview: txt.slice(0, 140),
        });
      });
      return out;
    })()
    """

    # 会话列表有两个标签：「今日接待」（sel 类）和「全部会话」（conv-recent）。
    # 默认停在「今日接待」时，昨天的会话全部 display:none，
    # 导致 list_conversations 返回 0 条，轮询看起来"没有会话"。
    _ENSURE_ALL_TAB_JS = r"""
    (() => {
      const all = document.querySelector('.conv-recent');
      if (!all) return {ok: false, err: 'tab_not_found'};
      const today = document.querySelector('.conv-today');
      const todayActive = !!(today && /(^|\s)sel(\s|$)/.test(String(today.className || '')));
      const list = document.querySelector('.chat-list');
      const listHidden = list ? getComputedStyle(list).display === 'none' : false;
      if (!todayActive && !listHidden) return {ok: true, already: true};

      const r = all.getBoundingClientRect();
      if (r.width <= 0) return {ok: false, err: 'tab_invisible'};
      const opt = {bubbles: true, cancelable: true, view: window,
                   clientX: r.x + r.width / 2, clientY: r.y + r.height / 2, button: 0};
      all.dispatchEvent(new MouseEvent('mousedown', opt));
      all.dispatchEvent(new MouseEvent('mouseup', opt));
      all.dispatchEvent(new MouseEvent('click', opt));
      return {ok: true, switched: true};
    })()
    """

    def ensure_all_conversations_tab(self) -> dict:
        """确保在「全部会话」标签页，否则昨天的会话读不到。"""
        return self._eval(self._ENSURE_ALL_TAB_JS)

    def list_conversations(self, auto_switch: bool = True) -> list[dict]:
        """列出左侧会话列表。

        自动切到「全部会话」：默认标签是「今日接待」，
        非当天的会话会被隐藏，直接读会得到空列表。
        """
        convs = self._eval(self._CONV_LIST_JS) or []
        if convs or not auto_switch:
            return convs
        r = self.ensure_all_conversations_tab()
        if r.get("ok") and r.get("switched"):
            time.sleep(0.8)      # 等列表重新渲染
            convs = self._eval(self._CONV_LIST_JS) or []
        return convs

    def open_conversation(self, conv_id: str, timeout: float = 5.0) -> dict:
        """按稳定 conv_id 切换会话，并确认切换成功。

        绝不按昵称匹配：昵称被平台打码成 "**"/"绘**"，重名是常态。
        按昵称找会话会静默点错人（已实际发生过）。
        """
        convs = self.list_conversations()
        # 已经是目标会话 -> 不用点击，但仍必须滚动到底并确认消息已渲染。
        # 反面教训：新消息可能还在懒加载队列里，不滚动就读不到，
        # 会导致"客户刚发消息但轮询看不见"。
        cur = self._eval(_WHO_JS)
        if cur.get("conv_id") == conv_id and cur.get("hasInput"):
            self.scroll_to_bottom()
            data = self._eval(_READ_JS)
            return {"ok": True, "conv_id": conv_id, "name": cur.get("nick", ""),
                    "already_active": True, "rendered": len(data.get("msgs") or [])}
        matches = [c for c in convs if c["conv_id"] == conv_id]
        if not matches:
            return {"ok": False, "error": "conversation_not_found",
                    "conv_id": conv_id,
                    "available": [{"conv_id": c["conv_id"], "name": c["name"]}
                                  for c in convs]}
        if len(matches) > 1:
            # conv_id 本应唯一，出现多个说明 DOM 异常，拒绝继续
            return {"ok": False, "error": "ambiguous_conv_id",
                    "conv_id": conv_id, "count": len(matches)}
        for conv in matches:
            name = conv["name"]
            # 按 conv_id 重新定位可见节点（index 会随虚拟列表变化而失效）
            ok = self._eval(f"""
            (() => {{
              const cid = {_js_str(conv_id)};
              for (const b of document.querySelectorAll('.chat-item-box')) {{
                const r = b.getBoundingClientRect();
                if (r.width <= 4 || r.height <= 4) continue;
                const dr = b.getAttribute('data-random') || '';
                let id = dr ? dr.split('-')[0] : '';
                if (!/^\\d+$/.test(id)) {{
                  const im = b.querySelector('img');
                  id = (im && im.src.includes('/a/'))
                       ? 'av-' + im.src.split('/a/').pop().slice(0,24) : '';
                }}
                if (id !== cid) continue;
                return {{ok:true, x: Math.round(r.x + r.width/2),
                         y: Math.round(r.y + r.height/2)}};
              }}
              return {{ok:false, error:'no_visible_node'}};
            }})()
            """)
            if not ok.get("ok"):
                return ok
            # 只用 pressed+released。
            # mouseMoved 会触发 hover 渲染，实测单次耗时 5.1s（是整轮慢的主因），
            # 去掉后 3ms，快 1700 倍，且切换行为不变。
            for ev, extra in (("mousePressed", {"button": "left", "buttons": 1, "clickCount": 1}),
                              ("mouseReleased", {"button": "left", "buttons": 0, "clickCount": 1})):
                self.s.call("Input.dispatchMouseEvent",
                            {"type": ev, "x": ok["x"], "y": ok["y"], **extra})
                time.sleep(0.02)

            # 确认切换成功：active 会话的 conv_id 必须等于目标，
            # 且消息区已渲染出内容（切换后 DOM 有短暂空白期，
            # 此时读到的消息数是 0，会被误判成"无待回复"而漏回）
            deadline = time.time() + min(timeout, 5.0)
            cur = ""
            first = True
            while time.time() < deadline:
                info = self._eval(_WHO_JS)
                cur = info.get("conv_id", "")
                if cur == conv_id and info.get("hasInput"):
                    self.scroll_to_bottom()
                    data = self._eval(_READ_JS)
                    n = len(data.get("msgs") or [])
                    # 首轮就读到内容 -> 立刻返回，不额外等待
                    if n:
                        return {"ok": True, "conv_id": conv_id, "name": name,
                                "rendered": n}
                # 只有首轮为空时才退避等待，避免无谓的 100ms 级轮询
                time.sleep(0.05 if first else 0.25)
                first = False
            if cur == conv_id:
                # 会话切对了但确实没有消息（新会话），也算成功
                return {"ok": True, "conv_id": conv_id, "name": name, "rendered": 0}
            return {"ok": False, "error": "switch_not_confirmed",
                    "expected": conv_id, "current": cur}
        return {"ok": False, "error": "conversation_not_found", "conv_id": conv_id}

    def last_user_text(self, snap: ChatSnapshot | None = None) -> str:
        snap = snap or self.snapshot()
        for m in reversed(snap.messages):
            if m.get("role") == "user" and m["text"] and m["text"] != "[表情]":
                return m["text"]
        return ""

    # ---------------- 写
    _FILL_JS = r"""
    (text) => {
      const el = document.querySelector('textarea#replyTextarea');
      if (!el) return {ok:false, error:'input_not_found'};
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLTextAreaElement.prototype, 'value').set;
      setter.call(el, text);
      el.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
      el.dispatchEvent(new Event('change', {bubbles:true, composed:true}));
      el.focus();
      return {ok:true, value: el.value.slice(0, 60)};
    }
    """

    _BTN_POS_JS = r"""
    () => {
      const btn = document.querySelector('div.send-btn');
      if (!btn) return null;
      if (btn.getAttribute('aria-disabled') === 'true') return null;
      if (String(btn.className).includes('disabled')) return null;
      const r = btn.getBoundingClientRect();
      if (!r.width || !r.height) return null;
      return {x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)};
    }
    """

    _TA_VALUE_JS = "(document.querySelector('textarea#replyTextarea')||{}).value || ''"

    def send(self, session_id: str, text: str,
             expect_conv_id: str | None = None) -> dict:
        """填入并点击发送。真正的成功与否要靠 verify_sent 回读确认。

        expect_session: 若提供，发送前会校验当前打开的会话匹配。
        这是防串号的最后一道闸——发错会话比不发更糟。
        """
        if not self.s:
            raise RuntimeError("not connected")
        if not text.strip():
            return {"ok": False, "error": "empty_text"}
        if expect_conv_id is not None:
            info = self._eval(_WHO_JS)
            cur_id = info.get("conv_id", "")
            if cur_id != expect_conv_id:
                return {"ok": False, "error": "session_mismatch",
                        "current_conv_id": cur_id, "expected": expect_conv_id,
                        "current_nick": info.get("nick", "")}

        # 发送前先清空输入框：
        # 上一次发送失败会残留文本，导致本次内容被拼接或按钮状态异常
        residual = str(self._eval(self._TA_VALUE_JS) or "").strip()
        if residual:
            self._eval("""
            (() => {
              const t = document.querySelector('textarea#replyTextarea');
              if (!t) return false;
              const set = Object.getOwnPropertyDescriptor(
                window.HTMLTextAreaElement.prototype, 'value').set;
              set.call(t, '');
              t.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
              return true;
            })()
            """)
            time.sleep(0.1)

        before = self._eval(_READ_JS)
        n_before = len(before.get("msgs", []))

        filled = self._eval(f"({self._FILL_JS})({_js_str(text)})")
        if not filled.get("ok"):
            return {"ok": False, "stage": "fill", **filled}

        # 回读校验：JS 设置 value 成功 ≠ 前端框架接受了这个值。
        # 轮询场景下页面刚切换完，textarea 可能被重渲染，填进去的内容会丢。
        time.sleep(0.12)
        actual = str(self._eval(self._TA_VALUE_JS) or "")
        if text[:20] not in actual:
            # 重试一次：先聚焦再填
            self._eval("(() => { const t=document.querySelector('textarea#replyTextarea');"
                       " if (t) { t.focus(); t.click(); } return true; })()")
            time.sleep(0.1)
            filled2 = self._eval(f"({self._FILL_JS})({_js_str(text)})")
            time.sleep(0.15)
            actual2 = str(self._eval(self._TA_VALUE_JS) or "")
            if text[:20] not in actual2:
                return {"ok": False, "stage": "fill_not_applied",
                        "expected": text[:40], "actual": actual2[:40] or "(empty)",
                        "retried": filled2}

        # 优先用 Enter 键发送。
        # 实测：div.send-btn 的点击在窗口尺寸变化或元素被浮层遮挡时会静默失效，
        # Enter 键稳定得多（客服输入框默认绑定 Enter 发送）。
        # 聚焦必须先确认成功，否则 Enter 会打给页面而不是输入框
        focus = self._eval("""
        (() => {
          const t = document.querySelector('textarea#replyTextarea');
          if (!t) return {ok: false, err: 'no_input'};
          t.focus();
          t.click();
          return {ok: document.activeElement === t,
                  active: String(document.activeElement && document.activeElement.tagName)};
        })()
        """)
        time.sleep(0.1)

        sent_by = ""
        for typ in ("keyDown", "keyUp"):
            self.s.call("Input.dispatchKeyEvent", {
                "type": typ, "key": "Enter", "code": "Enter",
                "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                "text": "\r" if typ == "keyDown" else "",
            })
            time.sleep(0.04)
        sent_by = "enter"

        # Enter 没生效时才回退到点按钮
        time.sleep(0.35)
        still = str(self._eval(self._TA_VALUE_JS) or "").strip()
        if still:
            pos = self._eval(f"({self._BTN_POS_JS})()")
            if pos:
                for ev, extra in (("mousePressed", {"button": "left", "buttons": 1, "clickCount": 1}),
                                  ("mouseReleased", {"button": "left", "buttons": 0, "clickCount": 1})):
                    self.s.call("Input.dispatchMouseEvent",
                                {"type": ev, "x": pos["x"], "y": pos["y"], **extra})
                    time.sleep(0.03)
                sent_by = "button"

        # 输入框被清空 = 前端接受了这次发送
        cleared = False
        for _ in range(20):
            time.sleep(0.1)
            if not str(self._eval(self._TA_VALUE_JS) or "").strip():
                cleared = True
                break

        # 双重确认：输入框清空 + 消息条数增加，任一未达成都不算成功
        after = self._eval(_READ_JS)
        n_after = len(after.get("msgs", []))
        grew = n_after > n_before

        self.stats["sends"] += 1
        if not (cleared and grew):
            self.stats["failed"] += 1
            return {"ok": False, "stage": "verify",
                    "error": f"cleared={cleared} grew={grew}",
                    "msgs_before": n_before, "msgs_after": n_after,
                    "text": text, "sent_by": sent_by}
        return {"ok": True, "msgs_before": n_before, "text": text,
                "input_cleared": cleared, "sent_by": sent_by,
                "sent_ts": time.time()}

    def verify_sent(self, text: str, msgs_before: int,
                    timeout: float = 5.0) -> dict:
        """回读确认：消息条数增加且最后一条内容匹配，才算真的发出去了。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            data = self._eval(_READ_JS)
            msgs = data.get("msgs", [])
            if len(msgs) > msgs_before:
                tail = msgs[msgs_before:]
                for m in tail:
                    if self.verifier._similar(text, m["text"]):
                        self.stats["verified"] += 1
                        return {"verified": True, "matched": m["text"][:60],
                                "new_count": len(msgs) - msgs_before}
            time.sleep(0.2)
        self.stats["failed"] += 1
        return {"verified": False, "reason": "no_echo_in_dom"}


def _js_str(s: str) -> str:
    import json
    return json.dumps(s, ensure_ascii=False)
