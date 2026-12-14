"""一键启动入口（被 VBS 调用，无控制台窗口）。

流程：检查环境 → 独立 Chrome → 客户端 + 轮询
全程只需双击一次。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def log(msg: str) -> None:
    try:
        os.makedirs("logs", exist_ok=True)
        with open("logs/boot.log", "a", encoding="utf-8") as f:
            import time
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def main() -> int:
    log("=== 一键启动 ===")
    try:
        from csagent.bootstrap import run
        # mode=dock：一键启动的定位是"挂在客服工作台旁边看一眼"，
        # 用 460×860 的右侧悬挂窗，而不是 1280×880 的全功能大窗。
        # 想要大窗：客户端里点「⇔ 紧凑」切回，或手动 app.py --mode full
        import os
        rc = run(send=True, open_client=True,
                 mode=os.environ.get("AGENT_MODE", "dock"))
        log(f"完成 rc={rc}")
        return rc
    except Exception:
        import traceback
        tb = traceback.format_exc()
        log("异常:\n" + tb)
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk(); r.withdraw()
            messagebox.showerror("启动失败", "启动时发生异常：\n\n" + tb[-1200:])
            r.destroy()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
