"""拼多多多多客服网页版探针。

用法（三选一）：
  A. 自动开浏览器（推荐）
     python probe/pdd_probe.py --launch

  B. 手动开 Chrome 再连
     chrome.exe --remote-debugging-port=9222 --user-data-dir=D:\\pdd-profile
     python probe/pdd_probe.py

  C. 只列标签页，不连
     python probe/pdd_probe.py --list

跑之前先手动扫码登录 mms.pinduoduo.com，并打开"多多客服"页面。
探针只读，不发送任何消息。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from csagent.cdp.client import CDPSession, NetworkRecorder, list_targets

PDD_HOSTS = ("pinduoduo.com", "yangkeduo.com", "pddpic.com")

# 判定一条 WS 帧是否"像聊天消息"：字段名和内容两头都要像
MSG_HINTS = ("msg", "content", "text", "chat", "session", "from", "to",
             "sender", "uid", "nick", "time")


def find_chrome() -> str | None:
    cands = [
        shutil.which("chrome"), shutil.which("chrome.exe"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        shutil.which("msedge"), shutil.which("msedge.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def launch(port: int, profile: str) -> subprocess.Popen | None:
    exe = find_chrome()
    if not exe:
        print("找不到 Chrome/Edge，请手动指定 --chrome-path")
        return None
    os.makedirs(profile, exist_ok=True)
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check",
            "https://mms.pinduoduo.com/"]
    print(f"启动: {exe}")
    print(f"  profile: {profile}")
    return subprocess.Popen(args)


def pick_target(targets: list[dict], url_hint: str | None) -> dict | None:
    pages = [t for t in targets if t.get("type") == "page"]
    if url_hint:
        pages = [t for t in pages if url_hint in t.get("url", "")] or pages
    if not pages:
        return None
    for t in pages:
        if any(h in t.get("url", "") for h in PDD_HOSTS):
            return t
    return pages[0]


def looks_like_message(payload: str) -> bool:
    p = payload.lower()
    if len(p) < 20 or len(p) > 20000:
        return False
    hit = sum(1 for h in MSG_HINTS if h in p)
    return hit >= 2


def analyze(rec: NetworkRecorder, duration: float) -> dict:
    snap = rec.snapshot()
    frames_total = 0
    candidates = []
    for rid, ws in snap["websockets"].items():
        url = ws.get("url", "")
        interesting = any(h in url for h in PDD_HOSTS) or "kefu" in url.lower() or "chat" in url.lower()
        for f in ws["frames"]:
            frames_total += 1
            if f["dir"] != "in":
                continue
            payload = f.get("payload", "")
            if looks_like_message(payload):
                try:
                    parsed = json.loads(payload)
                    keys = sorted(parsed.keys())[:12] if isinstance(parsed, dict) else ["<array>"]
                except Exception:
                    keys = [f"<non-json, {len(payload)} bytes>"]
                candidates.append({"url": url[:120], "keys": keys,
                                   "sample": payload[:300], "interesting": interesting})
    # HTTP 里找消息类接口
    msg_apis = [r for r in snap["responses"]
                if any(k in r["url"].lower() for k in
                       ("message", "chat", "session", "msg", "kefu", "conversation"))]
    return {"frames_total": frames_total, "ws_count": len(snap["websockets"]),
            "candidates": candidates, "msg_apis": msg_apis[:20],
            "responses_total": len(snap["responses"])}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--profile", default=os.path.join("data", "chrome-profile"))
    ap.add_argument("--launch", action="store_true", help="自动启动 Chrome")
    ap.add_argument("--chrome-path", default=None)
    ap.add_argument("--list", action="store_true", help="只列标签页")
    ap.add_argument("--url-hint", default=None, help="用 URL 子串选标签页")
    ap.add_argument("--duration", type=float, default=90.0, help="监听秒数")
    ap.add_argument("--out", default="data/probe/pdd_report.json")
    args = ap.parse_args()

    if args.chrome_path:
        os.environ["PDD_CHROME"] = args.chrome_path
    if args.launch:
        launch(args.port, args.profile)

    # 等调试端口就绪。用短超时，避免没开浏览器时干等几分钟。
    targets = []
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            targets = list_targets(port=args.port, timeout=0.6)
            if targets:
                break
        except Exception:
            pass
        time.sleep(0.5)
    if not targets:
        print(f"连不上 127.0.0.1:{args.port}。")
        print("")
        print("请用以下任一方式启动浏览器，然后重跑：")
        print(f"  1) 自动：python probe/pdd_probe.py --launch --duration 90")
        print(f"  2) 手动：chrome.exe --remote-debugging-port={args.port} "
              f"--user-data-dir=<某个目录> https://mms.pinduoduo.com/")
        return 2

    if args.list:
        for t in targets:
            print(f"{t.get('type'):10s} {t.get('url','')[:110]}")
        return 0

    tgt = pick_target(targets, args.url_hint)
    if not tgt:
        print("没有可用的 page target")
        return 2
    print(f"连接标签页: {tgt.get('url','')[:110]}")

    rec = NetworkRecorder()
    sess = CDPSession(tgt["webSocketDebuggerUrl"])
    sess.on_event(rec.handle)
    for domain in ("Network", "Page", "Runtime"):
        try:
            sess.call(f"{domain}.enable")
        except Exception as e:
            print(f"  enable {domain} 失败: {e}")

    print(f"\n开始监听 {args.duration:.0f}s —— 现在请给店铺发一条测试消息，或刷新客服页面。\n")

    # 逐秒打印进度，让用户知道还活着
    t0 = time.time()
    last = -1
    while time.time() - t0 < args.duration:
        time.sleep(1)
        n = rec.ws_frame_count()
        if n != last:
            print(f"  [{time.time()-t0:5.0f}s] WS 帧累计 {n}")
            last = n

    report = analyze(rec, args.duration)
    sess.close()

    print("\n" + "=" * 60)
    print(f"WebSocket 连接数 : {report['ws_count']}")
    print(f"WS 帧总数        : {report['frames_total']}")
    print(f"HTTP 响应数      : {report['responses_total']}")
    print(f"疑似消息帧       : {len(report['candidates'])}")
    print(f"疑似消息接口     : {len(report['msg_apis'])}")

    if report["candidates"]:
        print("\n--- 疑似消息帧样本 ---")
        for c in report["candidates"][:5]:
            print(f"  url={c['url']}")
            print(f"  keys={c['keys']}")
            print(f"  sample={c['sample'][:200]}")
    if report["msg_apis"]:
        print("\n--- 疑似消息接口 ---")
        for r in report["msg_apis"][:8]:
            print(f"  {r['status']} {r['url'][:110]}")

    print("\n--- 结论 ---")
    if report["candidates"]:
        print("✅ WS 帧里出现了疑似聊天消息，D 路线可行。下一步：确认字段映射到契约。")
        print("   需要重点确认：msg_id / sender_type / session_id / ts 四个字段。")
    elif report["frames_total"] > 0:
        print("⚠️  有 WS 帧但没有识别出聊天消息。可能：")
        print("   1. 页面还没进入客服会话，或没收到新消息")
        print("   2. 消息走的是加密帧/二进制帧")
        print("   3. 需要点开某个会话才开始推送")
    else:
        print("❌ 完全没有 WS 帧。可能：")
        print("   1. 标签页选错了（用 --list 看）")
        print("   2. 客服功能不在网页版，只在客户端")
        print("   3. 消息走轮询 HTTP（看 msg_apis）")

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n完整报告: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
