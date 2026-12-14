"""常驻轮询：持续发现新消息 -> 生成回复 -> 发送 -> 回读。

设计约束（都是踩坑后的结论）：
1. 会话定位一律用 conv_id，昵称只做展示（平台打码导致重名是常态）。
2. 只处理"客户最后发言、客服尚未回复"的会话，天然避免重复回复。
3. 会话列表的预览文本用于初筛，只有疑似有新消息才切换会话，
   避免每轮把所有会话都点一遍。
4. 每轮写 heartbeat，异常写 event；监控页据此判断存活与展示决策流。
5. 发送之间强制间隔，避免触发风控。
6. 任何单会话异常不阻塞其他会话。
"""
from __future__ import annotations

import hashlib
import signal
import sys
import time
import traceback
from dataclasses import dataclass, field

from .agent import Agent
from .kb import KnowledgeBase, RetrievalConfig, load_docs_all
from .pdd import PDDWebChat
from .store import Store


@dataclass
class PollConfig:
    interval: float = 1.0          # 活跃时轮询间隔（秒）
    idle_interval: float = 5.0     # 连续空闲后的间隔（秒），降低请求压力
    idle_after: int = 10           # 连续多少轮无新消息算"空闲"
    send_gap: float = 2.0          # 两次发送最小间隔，防风控
    max_per_cycle: int = 3         # 单轮最多处理几个会话，防爆量
    dry_run: bool = True           # 默认只生成不发送
    max_cycles: int = 0            # 0 = 无限
    settle: float = 0.35           # 切换会话后的稳定等待
    max_attempts: int = 3          # 同一条消息最多处理几次（重试上限）

    def key(self) -> str:
        return (f"i={self.interval}|idle={self.idle_interval}"
                f"|gap={self.send_gap}|max={self.max_per_cycle}"
                f"|dry={int(self.dry_run)}")


@dataclass
class CycleResult:
    cycle: int
    scanned: int = 0
    new_msgs: int = 0
    replied: int = 0
    handoff: int = 0
    errors: int = 0
    notes: list[str] = field(default_factory=list)


def make_idem_key(conv_id: str, agent_count: int, pending_text: str) -> tuple[str, str]:
    """构造幂等键。

    key 组成: conv_id | 已存在的客服消息条数 | 待回复内容哈希

    为什么必须带 agent_count：
      用户可能连发两条相同的"在吗"，文本哈希一样。
      但第二次之前必然多了一条客服回复，agent_count 不同，
      所以不会把第二条真实消息误判为重复而漏回。
    """
    tail = hashlib.sha1(pending_text.encode("utf-8")).hexdigest()[:12]
    return f"{conv_id}|{agent_count}|{tail}", tail


# 纯表情/纯标点等"无内容"消息：仍然要回，但用引导话术，不走 RAG
NON_CONTENT_HINTS = ("[表情]", "[图片]", "[语音]", "[视频]")

GREETING_FALLBACK = "在的，请问有什么可以帮您～"


def is_non_content(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if any(h in t for h in NON_CONTENT_HINTS):
        return True
    # 只剩标点也算无内容
    return all(not ch.isalnum() and not _is_cjk(ch) for ch in t)


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _stable_key(text: str) -> str:
    """内容指纹。用 sha1 而不是内置 hash：

    后者每个进程随机化，同一句话在两次运行里会得到不同 msg_id，
    决策记录因此无法跨进程关联，也没法复现线上问题。
    """
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]


def pending_user_messages(snap, include_non_content: bool = True) -> list[str]:
    """客户最后发言之后、客服还没回的内容。

    include_non_content=True 时，纯表情也会返回（用占位文本），
    避免"客户发表情 -> 永远不回"的情况。
    """
    out: list[str] = []
    for m in reversed(snap.messages):
        if m["role"] == "agent":
            break
        if m["role"] != "user":
            continue
        t = (m.get("text") or "").strip()
        if not t:
            continue
        if is_non_content(t):
            if include_non_content:
                out.append(t)
            continue
        out.append(t)
    return list(reversed(out))


class Poller:
    def __init__(self, agent: Agent, store: Store, channel: PDDWebChat,
                 cfg: PollConfig | None = None,
                 send_cfg=None, send_policy=None):
        self.agent = agent
        self.store = store
        self.ch = channel
        self.cfg = cfg or PollConfig()
        # 发送闸门：默认"人工确认"，与 cfg.dry_run 是两个不同概念 ——
        # dry_run 是调试（什么都不记），pending 是业务（进队列等人工点）。
        from .sendpolicy import SendConfig, SendPolicy
        self.send_cfg = send_cfg or SendConfig()
        self.send_policy = send_policy or SendPolicy(self.send_cfg)
        self._stop = False
        self._last_send = 0.0
        # 幂等键持久化在 SQLite，进程重启不会重复回复
        self._seen_this_run: set[str] = set()   # 仅用于同轮内快速去重
        # 按会话缓存真实 msg_id 映射：conv_id -> {content: msg_id}
        self._real_ids: dict[str, dict[str, str]] = {}
        self._real_ids_ok = False

    def _human_holding(self, cid: str) -> bool:
        """人工临时接管期内（例如客服刚手动回了一条）不自动回复。"""
        st = self.store.conv_state(cid)
        until = st.get("human_takeover_until")
        return bool(until) and float(until) > time.time()

    def _send_handoff_ack(self, cid: str, nick: str, state: dict) -> None:
        """转人工时发一次过渡话术。

        只发一次：重复发会让买家看到一串"已为您呼叫人工"，
        比不发更像机器人出故障。
        """
        if not self.send_cfg.auto_send or self.cfg.dry_run:
            return
        if state.get("ack_sent"):
            return
        ack = (self.send_cfg.handoff_ack_text or "").strip()
        if not ack:
            return
        sw = self.ch.open_conversation(cid)
        if not sw.get("ok"):
            return
        try:
            snap = self.ch.snapshot()
            n_before = len(snap.messages)
            sres = self.ch.send(cid, ack, expect_conv_id=cid)
            if sres.get("ok") and self.ch.verify_sent(ack, n_before, timeout=5).get("verified"):
                self.store.save_conv_state(cid, ack_sent=True, last_sent_at=time.time())
                self.store.add_outbox(cid, ack, kind="handoff_ack", status="sent")
                self.store.add_event("reply", f"[{nick}] 已发送转人工过渡话术",
                                     session_id=cid, conv_id=cid)
        except Exception as e:
            self.store.add_event("error", f"[{cid}] 过渡话术发送失败: {e}",
                                 conv_id=cid, level="error")

    # ---------------- 生命周期
    def request_stop(self, *_a) -> None:
        self._stop = True
        print("\n收到停止信号，正在退出…")

    def run(self) -> None:
        signal.signal(signal.SIGINT, self.request_stop)
        try:
            signal.signal(signal.SIGTERM, self.request_stop)
        except Exception:
            pass

        print(f"轮询启动  模式={'DRY-RUN' if self.cfg.dry_run else 'SEND'}  "
              f"间隔={self.cfg.interval}s（空闲 {self.cfg.idle_interval}s）"
              f"  单轮上限={self.cfg.max_per_cycle}")
        # 从数据库续接轮次编号：分段长跑时保持单调递增，便于统计
        last = self.store.latest_heartbeat()
        cycle = (last["cycle"] if last else 0)
        print(f"轮次从 {cycle + 1} 续接")
        while not self._stop:
            cycle += 1
            t0 = time.time()
            res = self._one_cycle(cycle)
            dur = (time.time() - t0) * 1000
            self.store.add_heartbeat(cycle, res.scanned, res.new_msgs, res.replied,
                                     res.handoff, res.errors, dur,
                                     note="; ".join(res.notes[:3]))
            print(f"[轮次 {cycle}] 扫描{res.scanned} 新消息{res.new_msgs} "
                  f"回复{res.replied} 转人工{res.handoff} 错误{res.errors} "
                  f"{dur:.0f}ms")
            if self.cfg.max_cycles and cycle >= self.cfg.max_cycles:
                break

            # 自适应间隔：有新消息就保持高频，连续空闲则退避
            if res.new_msgs > 0:
                self._idle_streak = 0
                wait = self.cfg.interval
            else:
                self._idle_streak = getattr(self, "_idle_streak", 0) + 1
                wait = (self.cfg.idle_interval
                        if self._idle_streak >= self.cfg.idle_after
                        else self.cfg.interval)

            # 可中断的 sleep
            end = time.time() + wait
            while time.time() < end and not self._stop:
                time.sleep(0.05)
        print("轮询已停止")

    def _flush_approved(self, res: CycleResult) -> None:
        """把人工已确认（approved）的草稿真正发出去。

        为什么放在轮询里而不是 Web 进程：Web 是 ThreadingHTTPServer，
        多线程；浏览器自动化必须单线程独占，否则两个请求同时点页面会互相踩。
        所以 Web 只改状态，真正发送统一由这里串行执行。
        """
        if self.cfg.dry_run:
            return
        try:
            pending = [r for r in self.store.outbox(status="approved")]
        except Exception:
            return
        for rec in pending:
            if self._stop:
                break
            cid = rec["session_id"]
            text = (rec["text"] or "").strip()
            if not text:
                self.store.update_outbox(rec["id"], status="failed",
                                         error="空内容")
                continue
            # 人工接管期间不发 AI 的稿子
            if self.store.conv_state(cid).get("handoff_active"):
                continue
            gap = time.time() - self._last_send
            if gap < self.cfg.send_gap:
                time.sleep(self.cfg.send_gap - gap)
            # 发送前把状态改成 sending，避免下一轮重复挑中同一条
            self.store.update_outbox(rec["id"], status="sending")
            sw = self.ch.open_conversation(cid)
            if not sw.get("ok"):
                self.store.update_outbox(rec["id"], status="approved",
                                         error="会话切换失败，稍后重试")
                res.errors += 1
                continue
            try:
                snap = self.ch.snapshot()
                n_before = len(snap.messages)
                sres = self.ch.send(cid, text, expect_conv_id=cid)
                self._last_send = time.time()
                if not sres.get("ok"):
                    self.store.update_outbox(rec["id"], status="failed",
                                             error=str(sres.get("error"))[:200])
                    res.errors += 1
                    self.store.add_event(
                        "error", f"[{cid}] 审批发送失败: {sres.get('error')}",
                        conv_id=cid, level="error")
                    continue
                v = self.ch.verify_sent(text, n_before, timeout=5)
                if v.get("verified"):
                    res.replied += 1
                    self.store.update_outbox(rec["id"], status="sent")
                    self.store.save_conv_state(cid, last_sent_at=time.time())
                    self.store.add_event("reply", f"[{cid}] 人工确认后已发送",
                                         conv_id=cid)
                else:
                    self.store.update_outbox(rec["id"], status="failed",
                                             error=f"回读失败:{v.get('reason')}")
                    res.errors += 1
            except Exception as e:
                self.store.update_outbox(rec["id"], status="failed",
                                         error=str(e)[:200])
                res.errors += 1
                self.store.add_event("error", f"[{cid}] 审批发送异常: {e}",
                                     conv_id=cid, level="error")

    # ---------------- 单轮
    def _one_cycle(self, cycle: int) -> CycleResult:
        res = CycleResult(cycle=cycle)
        # 每轮重置：这个集合只用于"同一轮内避免重复处理同一会话"，
        # 不清空的话 dry-run 只会在第一轮生效，之后永远显示新消息 0。
        self._seen_this_run.clear()

        # 先把人工已确认的草稿发出去：审批链路必须闭环，
        # 否则界面上点了"发送"之后什么都发生不了。
        self._flush_approved(res)

        try:
            convs = self.ch.list_conversations()
            # 用列表预览做初筛：只有"最后一条像是客户发言"的会话才值得点进去
            convs = [c for c in convs if self._worth_opening(c)]
        except Exception as e:
            res.errors += 1
            res.notes.append(f"列会话失败:{e}")
            self.store.add_event("error", f"列出会话失败: {e}", level="error")
            self.ch.recover()
            return res

        res.scanned = len(convs)

        processed = 0
        for conv in convs:
            if self._stop or processed >= self.cfg.max_per_cycle:
                break
            cid = conv["conv_id"]
            try:
                # 关键：读消息走接口，不切换 UI。
                # 之前在 UI 里逐会话切换，浏览器界面会疯狂跳动，且每轮 2 秒。
                msgs = self.ch.fetch_messages_api(cid, size=30)
                if not msgs:
                    res.notes.append(f"{cid} 接口无数据")
                    continue

                # 同步到 messages 表：会话记录页与首响时长指标都依赖它。
                # 用 INSERT OR IGNORE，重复同步不会产生脏数据。
                self.store.insert_messages_bulk([
                    {"msg_id": m["msg_id"], "session_id": cid,
                     "content": m["text"], "ts": m["ts"],
                     "sender_type": m["role"],
                     "recv_ts": m["ts"] or time.time(),
                     "user_id": ""}
                    for m in msgs if m.get("msg_id")
                ])

                pend = self._pending_from_api(msgs)
                if not pend:
                    continue

                # 买家连发聚合：把这一轮所有待回复的用户消息合并成一次提问。
                #
                # 这是对"只取 pend[-1]"的修正。原来的写法下，
                # 「在吗」「165」「120」「穿多大码」只有最后一条会被处理，
                # 前三条永久丢失 —— 尺码推理因此拿不到身高体重。
                #
                # 只在本轮内合并（不跨轮缓冲）：跨轮等待会延迟首响，
                # 而首响是客服考核指标，代价比"合并得不够干净"更大。
                raw_texts = [str(m.get("text") or "").strip() for m in pend]
                raw_texts = [t for t in raw_texts if t]
                q = self._combine_burst(raw_texts)
                real_id = pend[-1]["msg_id"]

                # 纯表情/图片：不走 RAG，直接引导
                if is_non_content(q):
                    q = GREETING_FALLBACK

                self._seen_this_run.add(cid)
                res.new_msgs += 1
                processed += 1

                # 真实 msg_id 直接来自接口，不需要额外请求
                if real_id:
                    key, tail = f"pdd|{real_id}", real_id
                else:
                    agent_count = sum(1 for m in msgs if m["role"] == "agent")
                    key, tail = make_idem_key(cid, agent_count, q)

                if key in self._seen_this_run and key != cid:
                    continue
                skip, rec = self.store.check_handled(key, self.cfg.max_attempts)
                if skip:
                    reason = ("已处理" if rec and rec["status"] == "done"
                              else f"重试超限({rec['attempts']}次)")
                    res.notes.append(f"{cid}跳过:{reason}")
                    continue

                # 真正要发送时才切窗口
                self._handle_one(cid, conv.get("name", ""), q, msgs, res,
                                 idem_key=key, tail=tail, agent_count=0, real_id=real_id)
            except Exception as e:
                res.errors += 1
                res.notes.append(f"{cid}异常")
                self.store.add_event("error", f"{cid}: {e}", conv_id=cid, level="error")
                traceback.print_exc()
        return res

    @staticmethod
    def _combine_burst(texts: list[str]) -> str:
        """把连发的多条消息合并成一次提问。

        规则：跳过纯表情/纯标点，其余用"，"拼接。
        为什么要拼而不是只取最后一条：买家说"在吗"+"165 120"+"穿多大码"时，
        只取最后一条就丢了身高体重，尺码推理直接失效。
        """
        kept = [t for t in texts if t and not is_non_content(t)]
        if not kept:
            return texts[-1] if texts else ""
        if len(kept) == 1:
            return kept[0]
        return "，".join(kept)

    @staticmethod
    def _pending_from_api(msgs: list[dict]) -> list[dict]:
        """从接口消息列表里找出待回复的用户消息。

        规则：从末尾往前，遇到 agent 消息就停；
        途中收集的 user 消息就是待回复的。

        两个必须排除的类型：
        - role == system：系统提示（催促/超时），不回复
        - kind == system：type=31 的系统消息，from.role 也是 user，
          不排除会被当成客户提问
        """
        out = []
        for m in reversed(msgs):
            if m.get("role") == "agent":
                break
            if m.get("kind") == "system" or m.get("role") == "system":
                continue
            if m.get("role") == "user":
                t = (m.get("text") or "").strip()
                if t:
                    out.append(m)
        return list(reversed(out))

    @staticmethod
    def _pending_hint(conv: dict) -> int:
        """保留打分接口用于展示/日志，但**不再用于跳过会话**。

        教训：平台会把会话列表的 preview 替换成系统提示，
        导致基于 preview 的判断完全失真——真实待回复的消息被漏掉。
        正确做法是：进入会话读真实消息再判断。
        """
        p = conv.get("preview") or ""
        score = 0
        if "催促" in p:
            score += 4
        if "已等待" in p:
            score += 4
        if "超时" in p:
            score += 3
        return score

    @classmethod
    def _worth_opening(cls, conv: dict, threshold: int = 0) -> bool:
        """永远返回 True —— 必须进会话读真实消息。

        宁可每轮多付一次切换开销（~100ms），也不能漏回复。
        之前用 preview 做初筛导致漏回，是最严重的功能缺陷。
        """
        return True

    def _handle_one(self, cid: str, nick: str, question: str, msgs: list[dict],
                    res: CycleResult, idem_key: str = "", tail: str = "",
                    agent_count: int = 0, real_id: str = "") -> None:
        # 会话状态一眼看全：暂停/接管/已声明身份/绑定商品都从这里来。
        # 这是"界面上点了暂停，轮询器真的停手"的唯一实现路径。
        state = self.store.conv_state(cid)
        self.store.save_conv_state(cid, last_seen_at=time.time(),
                                   conv_title=nick or state.get("conv_title") or "")
        if not state.get("conv_title") and nick:
            state = self.store.conv_state(cid)

        # 1) 人工已接管：一句话都不回，但要把"为什么跳过"记下来，
        #    否则运营会以为系统坏了。
        if state.get("handoff_active") or self._human_holding(cid):
            res.notes.append(f"{cid} 人工接管中，跳过")
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        "", True, "done")
            self.store.add_event("skip", f"[{nick}] 人工接管中，未自动回复",
                                 session_id=cid, conv_id=cid)
            return

        # 2) 硬转人工是否由买家主动要求 —— 这类要立刻锁会话并发过渡话术，
        #    不能让买家对着机器人反复说"转人工"。
        from .sendpolicy import is_manual_handoff_request
        manual_request = is_manual_handoff_request(question)

        # 3) 商品识别：识别不出就继续（通用问答），歧义才转人工
        product, ambiguous = self.agent.identify_product(question)
        if ambiguous:
            from .catalog import AMBIGUOUS_PRODUCT
            res.handoff += 1
            self.store.set_handoff(cid, AMBIGUOUS_PRODUCT, nick)
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        "", True, "done")
            self.store.add_event("handoff", f"[{nick}] {question[:40]} → 商品歧义",
                                 session_id=cid, conv_id=cid)
            print(f"    {cid} 商品歧义，转人工")
            return
        if product and product.get("product_id") != state.get("product_id"):
            # 换商品时清掉旧商品留下的上下文，避免拿 A 商品的参数答 B 商品
            self.store.save_conv_state(cid, product_id=product["product_id"])

        r = self.agent.reply(question, product=product)
        self.store.add_decision(
            msg_id=f"poll-{cid}-{_stable_key(question)}",
            session_id=cid, intent=r.intent, confidence=r.confidence,
            handoff=r.handoff, handoff_reason=r.handoff_reason,
            signal=float(r.trace.get("signal") or 0.0),
            grounding=float(r.trace.get("grounding") or 0.0),
            latency_ms=0.0,
            method=str(r.trace.get("method") or ""),
        )

        if r.handoff or manual_request:
            reason = r.handoff_reason or "买家主动要求转人工"
            res.handoff += 1
            self.store.set_handoff(cid, reason, nick)
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        r.text, True, "done")
            self.store.add_event("handoff",
                                 f"[{nick}] {question[:40]} → 转人工({reason})",
                                 session_id=cid, conv_id=cid)
            print(f"    {cid} 转人工: {reason}")
            # 4) 转人工过渡话术：只发一次。
            #    买家说了"转人工"却一声不吭，体验极差，也拉低回复率。
            self._send_handoff_ack(cid, nick, state)
            return

        # 5) 发送闸门：默认人工确认，8 道闸严格判定
        decision = self.send_policy.check(
            {"reply": r.text, "intent": r.intent, "confidence": r.confidence,
             "handoff": r.handoff, "guard": r.trace.get("guard")},
            conv_id=cid, store=self.store)

        text_to_send = r.text
        # AI 首次身份声明：只在真的准备发出去时加
        if decision.should_send and self.send_cfg.ai_intro_enabled \
                and not state.get("ai_intro_sent"):
            from .sendpolicy import prepend_ai_intro
            text_to_send = prepend_ai_intro(r.text, self.send_cfg.ai_intro_text,
                                            self.send_cfg.max_reply_chars)

        # 6) 不自动发：进审批队列等人工确认。
        #    dry-run 语义保持不变（不进队列、不写 handled），供调试用。
        if not decision.should_send or self.cfg.dry_run:
            if self.cfg.dry_run:
                self.store.add_event("skip", f"[{nick}] {question[:40]} → dry-run 未发送",
                                     session_id=cid, conv_id=cid)
                print(f"    {cid} dry-run: {r.text[:50]}")
                return
            oid = self.store.add_outbox(
                cid, text_to_send, kind="answer", status="pending",
                reason=decision.reason, intent=r.intent,
                confidence=r.confidence, handoff=False)
            res.notes.append(f"{cid} 待确认（{decision.reason}）")
            self.store.add_event("skip", f"[{nick}] {question[:30]} → 待人工确认"
                                         f"（{decision.reason}）" if decision.reason
                                 else f"[{nick}] {question[:30]} → 待人工确认",
                                 session_id=cid, conv_id=cid)
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        r.text, False, "done")
            print(f"    {cid} 待确认 #{oid}: {decision.reason} | {r.text[:40]}")
            return

        # 7) 限速
        gap = time.time() - self._last_send
        if gap < self.cfg.send_gap:
            time.sleep(self.cfg.send_gap - gap)

        # 只有真的要发送时才切窗口（读消息走接口，不切）
        sw = self.ch.open_conversation(cid)
        if not sw.get("ok"):
            res.errors += 1
            self.store.add_event("error", f"{cid} 切换失败，放弃发送", conv_id=cid, level="error")
            return
        snap = self.ch.snapshot()
        n_before = len(snap.messages)

        sres = self.ch.send(cid, text_to_send, expect_conv_id=cid)
        self._last_send = time.time()
        self.send_policy.record_send()
        if not sres.get("ok"):
            res.errors += 1
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        text_to_send, False, "failed")
            self.store.add_event("error", f"{cid} 发送失败: {sres.get('error')}",
                                 conv_id=cid, level="error")
            return

        v = self.ch.verify_sent(text_to_send, n_before, timeout=5)
        if v.get("verified"):
            res.replied += 1
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        text_to_send, False, "done")
            self.store.add_outbox(cid, text_to_send, kind="answer", status="sent")
            self.store.save_conv_state(cid, last_sent_at=time.time(),
                                       ai_intro_sent=True)
            self.store.add_event("reply",
                                 f"[{nick}] {question[:30]} → {text_to_send[:40]}",
                                 session_id=cid, conv_id=cid)
            print(f"    {cid} 已发送并回读确认: {text_to_send[:50]}")
        else:
            res.errors += 1
            if idem_key:
                self.store.mark_handled(idem_key, cid, tail, agent_count,
                                        text_to_send, False, "failed")
            self.store.add_event("error", f"{cid} 回读失败: {v.get('reason')}",
                                 conv_id=cid, level="error")
