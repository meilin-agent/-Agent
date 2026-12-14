"""常驻轮询入口。

用法:
  python tools/poll.py                 # dry-run，默认 4 秒一轮
  python tools/poll.py --send          # 真实发送
  python tools/poll.py --cycles 3      # 只跑 3 轮（调试用）
  python tools/poll.py --interval 5 --max 2
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from csagent.agent import Agent
from csagent.embedder import get_embedder
from csagent.generator import LLMGenerator
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs_all
from csagent.llm import LLMClient
from csagent.pdd import PDDWebChat
from csagent.poller import PollConfig, Poller
from csagent.sendpolicy import SendConfig
from csagent.store import Store


def store_products(db_path: str = "data/agent.db") -> list[dict]:
    """读商品库。失败返回空列表 —— 没有商品也要能启动。"""
    try:
        s = Store(db_path)
        try:
            return s.list_products()
        finally:
            s.close()
    except Exception:
        return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="真实发送（默认 dry-run）")
    ap.add_argument("--interval", type=float, default=1.0,
                    help="活跃时轮询间隔（秒）")
    ap.add_argument("--idle-interval", type=float, default=5.0,
                    help="连续空闲后的间隔（秒）")
    ap.add_argument("--gap", type=float, default=2.0, help="两次发送最小间隔")
    ap.add_argument("--max", type=int, default=3, help="单轮最多处理会话数")
    ap.add_argument("--cycles", type=int, default=0, help="0=无限")
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--port", type=int, default=9222)
    args = ap.parse_args()

    emb, kind, detail = get_embedder()
    print(f"向量方案: {kind} ({detail})")
    kb = KnowledgeBase(load_docs_all(), embedder=emb)
    # 读取界面配置（设置页保存的阈值/间隔），命令行参数优先级更高
    from csagent.config import load as load_cfg
    _cfg = load_cfg()
    print(f"配置: min_signal={_cfg.get('min_signal')} "
          f"min_confidence={_cfg.get('min_confidence')} "
          f"poll={_cfg.get('poll_interval')}s idle={_cfg.get('idle_interval')}s")
    llm = LLMClient()
    gen = LLMGenerator(llm) if llm.available else None
    if gen:
        print(f"LLM 已启用: {llm.model} @ {llm.base_url}")
    else:
        print("未配置 LLM_API_KEY，使用抽取式生成")
    from csagent.agent import Policy
    policy = Policy(
        min_signal=float(_cfg.get("min_signal", 0.25)),
        min_confidence=float(_cfg.get("min_confidence", 0.45)),
    )
    # 商品库接入：没有商品也能跑，只是少了自动识别与商品参数应答
    products = store_products(args.db)
    if products:
        print(f"商品库: {len(products)} 个商品已载入")
    else:
        print("商品库为空（可在客户端「商品库」页添加，或导入商品表）")
    agent = Agent(kb, RetrievalConfig(), generator=gen, policy=policy,
                  products=products)

    # 发送闸门：默认人工确认。--send 只表示"允许物理发送"，
    # 是否自动发由 auto_send 决定，两者是不同概念。
    send_cfg = SendConfig(
        auto_send=bool(_cfg.get("auto_send", False)) and args.send,
        min_confidence=float(_cfg.get("auto_send_min_confidence", 0.55)),
        conv_cooldown_sec=int(_cfg.get("conv_cooldown_sec", 8)),
        rate_per_min=int(_cfg.get("rate_per_min", 6)),
        daily_limit=int(_cfg.get("daily_limit", 500)),
        max_reply_chars=int(_cfg.get("max_reply_chars", 480)),
        ai_intro_enabled=bool(_cfg.get("ai_intro_enabled", True)),
        ai_intro_text=str(_cfg.get("ai_intro_text") or ""),
        handoff_ack_text=str(_cfg.get("handoff_ack_text") or ""),
    )
    print(f"发送模式: {'自动发送' if send_cfg.auto_send else '人工确认'}"
          f"（每分钟 {send_cfg.rate_per_min} 条 / 单日 {send_cfg.daily_limit} 条）")
    store = Store(args.db)
    ch = PDDWebChat()
    try:
        ch.connect(port=args.port)
    except Exception as e:
        print(f"无法连接浏览器调试端口 127.0.0.1:{args.port}")
        print(f"  原因: {str(e)[:100]}")
        print("")
        print("请先双击「一键启动.vbs」自动拉起浏览器，或手动用 --remote-debugging-port=9222 启动。")
        print("登录拼多多商家后台，并打开「网页版客服平台」，然后重试。")
        return 2

    # 命令行显式给了就用命令行，否则用界面配置
    interval = args.interval if args.interval != 1.0 else float(_cfg.get("poll_interval", 1.0))
    idle = args.idle_interval if args.idle_interval != 5.0 else float(_cfg.get("idle_interval", 5.0))
    cfg = PollConfig(interval=interval, idle_interval=idle,
                     send_gap=args.gap, max_per_cycle=args.max,
                     dry_run=not args.send, max_cycles=args.cycles)
    store.add_event("start", f"轮询启动 {cfg.key()}", level="info")
    try:
        Poller(agent, store, ch, cfg, send_cfg=send_cfg).run()
    finally:
        store.add_event("stop", "轮询停止", level="info")
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
