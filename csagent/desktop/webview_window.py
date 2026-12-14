"""用 pywebview 实现的原生桌面窗口。

三种形态（`--mode`）：

  full     常规大窗 1280×880（默认，做全功能管理用）
  dock     悬挂侧栏 460×860，贴屏幕右侧，可置顶（配合客服工作台边看边用）
  compact  紧凑悬浮 420×720，贴右下角，置顶

为什么用 pywebview 的 `on_top` 而不是 ctypes 强推 HWND_TOPMOST：
- pywebview 内部的窗口管理器自己维护置顶状态，外部改 HWND 会被它撤销；
- Chromium 系窗口失焦时会丢 TOPMOST，需要常驻守护线程反复重设；
- 用原生 `on_top` 参数后，切换置顶只需重建窗口一次，稳定且无忙轮询。

置顶开关通过 js_api 暴露给页面（`window.pywebview.api.set_topmost`），
页面上的「📌 置顶」按钮即调用它。
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback

from ..web.app import make_handler

TITLE = "客服 Agent 控制台"

# 形态参数：(宽, 高, 是否置顶, 是否贴边)
MODES = {
    "full":    dict(w=1280, h=880, topmost=False, dock=False, min=(960, 640)),
    "dock":    dict(w=460,  h=860, topmost=True,  dock=True,  min=(380, 560)),
    "compact": dict(w=420,  h=720, topmost=True,  dock=True,  min=(340, 480)),
}


def _work_area() -> tuple[int, int, int, int]:
    """返回主屏可用工作区 (left, top, right, bottom)，已扣掉任务栏。"""
    try:
        import ctypes

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        r = RECT()
        # SPI_GETWORKAREA = 0x0030
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
        if r.right > r.left and r.bottom > r.top:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1040


class DesktopApp:
    def __init__(self, port: int = 8765, db: str = "data/agent.db",
                 mode: str = "full"):
        self.port = port
        self.db = db
        self.mode = mode if mode in MODES else "full"
        self.url = f"http://127.0.0.1:{port}"
        self.httpd = None
        self._server_thread = None
        self._window = None
        self._topmost = bool(MODES[self.mode]["topmost"])
        self._restart = False

    # ---------------- 后端
    def _start_server(self) -> None:
        from http.server import ThreadingHTTPServer
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port),
                                         make_handler(self.db))
        self._server_thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self._server_thread.start()
        import urllib.request
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"{self.url}/health", timeout=1):
                    return
            except Exception:
                time.sleep(0.1)

    def _stop_server(self) -> None:
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass

    def _already_running(self) -> bool:
        import urllib.request
        try:
            with urllib.request.urlopen(f"{self.url}/health", timeout=1.5) as r:
                return r.status == 200
        except Exception:
            return False

    # ---------------- 窗口几何
    def _geometry(self) -> dict:
        cfg = MODES[self.mode]
        w, h = cfg["w"], cfg["h"]
        if not cfg["dock"]:
            return {"width": w, "height": h, "x": None, "y": None}
        left, top, right, bottom = _work_area()
        # 贴右侧，留 8px 边距；高度撑满但不超过工作区
        h = min(h, (bottom - top) - 16)
        x = right - w - 8
        y = top + 8
        return {"width": w, "height": h, "x": max(left, x), "y": y}

    # ---------------- 供页面调用的 JS API
    def _make_api(self):
        app = self

        class Api:
            def get_topmost(self):
                return bool(app._topmost)

            def set_topmost(self, flag):
                """切换置顶。返回 {ok, topmost, detail}。

                重建窗口才能真正改变置顶状态；重建走 webview.start() 的
                返回值 → 外层循环重新建窗，避免在主线程里析构自己。
                """
                flag = bool(flag)
                if flag == app._topmost:
                    return {"ok": True, "topmost": flag, "detail": ""}
                app._topmost = flag
                app._restart = True
                try:
                    if app._window is not None:
                        app._window.destroy()
                except Exception as e:
                    return {"ok": False, "topmost": app._topmost,
                            "detail": f"关闭窗口失败：{e}"}
                return {"ok": True, "topmost": flag, "detail": ""}

            def get_mode(self):
                return app.mode

            def set_mode(self, mode):
                """切换形态（full / dock / compact），同样走重建。"""
                if mode not in MODES:
                    return {"ok": False, "detail": "未知形态"}
                if mode == app.mode:
                    return {"ok": True, "mode": mode, "detail": ""}
                app.mode = mode
                app._topmost = bool(MODES[mode]["topmost"])
                app._restart = True
                try:
                    if app._window is not None:
                        app._window.destroy()
                except Exception as e:
                    return {"ok": False, "detail": str(e)}
                return {"ok": True, "mode": mode, "detail": ""}

            def minimize(self):
                try:
                    app._window.minimize()
                    return {"ok": True}
                except Exception as e:
                    return {"ok": False, "detail": str(e)}

        return Api()

    # ---------------- 主入口
    def run(self) -> int:
        if self._already_running():
            self._show_info(
                "客服 Agent 已在运行。\n\n"
                f"浏览器访问：{self.url}\n\n"
                "如果看不到窗口，说明它被最小化或藏在其他窗口后面。\n"
                "需要重启请先在任务管理器结束 pythonw.exe。")
            return 0
        try:
            self._start_server()
        except OSError as e:
            self._show_error(f"端口 {self.port} 被占用，请关闭其他实例后重试。\n\n{e}")
            return 1
        except Exception as e:
            self._show_error(f"后端启动失败：\n{e}")
            return 1

        try:
            import webview
        except ImportError:
            self._stop_server()
            self._show_error(
                "缺少 pywebview。请在命令行执行：\n\n    pip install pywebview\n\n"
                "安装后重新启动本程序。")
            return 1

        try:
            # 重建循环：切换置顶/形态会 destroy 当前窗口，这里重新建一个。
            for _ in range(6):
                self._restart = False
                geo = self._geometry()
                cfg = MODES[self.mode]
                _log(f"创建窗口 mode={self.mode} on_top={self._topmost} geo={geo}")
                self._window = webview.create_window(
                    TITLE,
                    self.url,
                    width=geo["width"], height=geo["height"],
                    x=geo["x"], y=geo["y"],
                    min_size=cfg["min"],
                    resizable=True,
                    on_top=self._topmost,
                    background_color="#0f1115",
                    text_select=True,
                    js_api=self._make_api(),
                )
                if not self._topmost:
                    threading.Thread(target=self._bring_front,
                                     daemon=True).start()
                webview.start(debug=False, private_mode=False)
                if not self._restart:
                    break
                _log("窗口重建中…")
            _log("窗口循环结束")
        except Exception as e:
            tb = traceback.format_exc()
            _log("窗口异常:\n" + tb)
            self._show_error(f"窗口创建失败：\n{e}")
            return 1
        finally:
            self._stop_server()
        return 0

    def _bring_front(self) -> None:
        """非置顶模式下，启动时把窗口提到最前一次（之后不再抢焦点）。"""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            for _ in range(40):
                time.sleep(0.25)
                hwnd = user32.FindWindowW(None, TITLE)
                if not hwnd:
                    continue
                try:
                    user32.ShowWindow(hwnd, 9)      # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
                    _log(f"窗口置前 hwnd={hwnd}")
                except Exception as e:
                    _log(f"置前失败: {e}")
                return
        except Exception:
            pass

    @staticmethod
    def _show_info(msg: str) -> None:
        print(msg)
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk(); r.withdraw()
            messagebox.showinfo("客服 Agent", msg)
            r.destroy()
        except Exception:
            pass

    @staticmethod
    def _show_error(msg: str) -> None:
        print(msg)
        try:
            import webview
            webview.create_window("启动失败", html=(
                "<div style='font-family:Microsoft YaHei;padding:24px;"
                "background:#0f1115;color:#e6e9ef;height:100vh'>"
                f"<h3 style='color:#f85149'>启动失败</h3>"
                f"<pre style='white-space:pre-wrap;color:#8b93a3'>{msg}</pre>"
                "</div>"), width=560, height=320)
            webview.start()
        except Exception:
            try:
                import tkinter as tk
                from tkinter import messagebox
                r = tk.Tk(); r.withdraw()
                messagebox.showerror("客服 Agent 启动失败", msg)
                r.destroy()
            except Exception:
                pass


def _log(msg: str) -> None:
    """pythonw 没有控制台，把关键信息写到文件，出问题能查。"""
    try:
        os.makedirs("logs", exist_ok=True)
        with open(os.path.join("logs", "desktop.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def run(port: int = 8765, db: str = "data/agent.db", mode: str = "full") -> int:
    _log(f"=== 启动 port={port} db={db} mode={mode} ===")
    try:
        rc = DesktopApp(port, db, mode).run()
        _log(f"=== 退出 rc={rc} ===")
        return rc
    except Exception:
        tb = traceback.format_exc()
        _log("未捕获异常:\n" + tb)
        DesktopApp._show_error("程序异常：\n\n" + tb[-1200:])
        return 1
