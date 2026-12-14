"""客服 Agent 桌面客户端入口。

双击 run_client.bat，或运行：python app.py
加 --web 参数则用浏览器模式打开。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--web", action="store_true",
                    help="用默认浏览器打开（不使用桌面窗口）")
    ap.add_argument("--mode", default="full",
                    choices=["full", "dock", "compact"],
                    help="窗口形态：full 大窗 / dock 悬挂侧栏 / compact 紧凑悬浮")
    a = ap.parse_args()

    if a.web:
        import threading
        import time
        import webbrowser
        from csagent.web.app import serve
        threading.Thread(
            target=lambda: (time.sleep(1.0),
                            webbrowser.open(f"http://127.0.0.1:{a.port}")),
            daemon=True).start()
        serve(a.db, "127.0.0.1", a.port)
        return 0

    from csagent.desktop import run
    return run(a.port, a.db, a.mode)


if __name__ == "__main__":
    sys.exit(main())
