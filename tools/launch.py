"""后台启动器：无窗口拉起客户端 + 轮询器。

关键约束（踩过的坑）：
1. **绝不调用 powershell / cmd 做状态检查**。
   每调一次就闪一个黑色窗口，一次启动要查 5-6 次，用户看到一堆弹窗。
   改用 ctypes 直接调 Win32 API，零进程、零窗口。
2. 子进程用 DETACHED_PROCESS 启动，父进程退出不受影响。
3. PID 直接来自 Popen 返回值，不靠枚举进程反查。

用法：
    pythonw tools/launch.py           启动（dry-run）
    pythonw tools/launch.py --send    启动（真实发送）
    python  tools/launch.py --status  查看状态
    python  tools/launch.py --stop    停止
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

PID_FILE = os.path.join(ROOT, "data", "agent.pid")
LOG_DIR = os.path.join(ROOT, "logs")
PYW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
if not os.path.exists(PYW):
    PYW = sys.executable

# Win32 常量
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

_k32 = ctypes.windll.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _alive(pid: int) -> bool:
    """用 Win32 API 判断进程是否存活。不启动任何子进程。"""
    if not pid:
        return False
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wt.DWORD()
        if _k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return False
    finally:
        _k32.CloseHandle(h)


def _kill(pid: int) -> bool:
    """用 Win32 API 结束进程。不启动 taskkill。"""
    if not pid:
        return False
    h = _k32.OpenProcess(0x0001, False, int(pid))   # PROCESS_TERMINATE
    if not h:
        return False
    try:
        return bool(_k32.TerminateProcess(h, 1))
    finally:
        _k32.CloseHandle(h)


def _write_pids(pids: dict) -> None:
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            json.dump(pids, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _read_pids() -> dict:
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _port_open(port: int, path: str = "/health", timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}",
                                    timeout=timeout):
            return True
    except Exception:
        return False


def spawn(name: str, args: list[str]) -> int:
    """启动一个完全脱离父进程的子进程，返回真实 PID。

    不经过 cmd / shell，因此不会闪任何窗口。
    """
    os.makedirs(LOG_DIR, exist_ok=True)
    logpath = os.path.join(LOG_DIR, f"{name}.log")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = ROOT
    env["PYTHONUNBUFFERED"] = "1"
    try:
        logf = open(logpath, "a", encoding="utf-8", buffering=1)
        logf.write(f"\n===== {name} start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        logf.flush()
    except Exception:
        logf = subprocess.DEVNULL

    try:
        p = subprocess.Popen(
            [PYW, "-u"] + args,
            cwd=ROOT, env=env,
            stdout=logf, stderr=logf, stdin=subprocess.DEVNULL,
            creationflags=(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
                           | CREATE_NO_WINDOW),
            close_fds=True,
        )
    except Exception:
        return 0
    finally:
        try:
            if logf is not subprocess.DEVNULL:
                logf.close()
        except Exception:
            pass
    return p.pid


def cmd_start(send: bool) -> int:
    pids = {k: v for k, v in _read_pids().items() if k in ("client", "poller")}

    # 客户端窗口（pywebview）
    if not _port_open(8765):
        pids["client"] = spawn("client", ["app.py", "--port", "8765"])
        for _ in range(40):
            time.sleep(0.4)
            if _port_open(8765):
                break
    ok_client = _port_open(8765)

    # 轮询器
    if not _alive(pids.get("poller", 0)):
        args = ["tools/poll.py"] + (["--send"] if send else [])
        pids["poller"] = spawn("poller", args)

    _write_pids(pids)
    time.sleep(1.5)
    ok_poll = _alive(pids.get("poller", 0))
    return 0 if (ok_client and ok_poll) else 1


def cmd_stop() -> int:
    pids = _read_pids()
    for name in ("poller", "client", "dashboard"):
        pid = pids.get(name)
        if pid and _alive(pid):
            _kill(pid)
    try:
        os.remove(PID_FILE)
    except Exception:
        pass
    return 0


def cmd_status() -> int:
    pids = _read_pids()
    c_ok = _port_open(8765)
    p_ok = _alive(pids.get("poller", 0))
    print(f"客户端  : {'运行中' if c_ok else '未运行'}  (PID {pids.get('client', '-')})")
    print(f"轮询器  : {'运行中' if p_ok else '未运行'}  (PID {pids.get('poller', '-')})")
    print(f"访问    : http://127.0.0.1:8765")
    print(f"日志    : {LOG_DIR}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.stop:
        return cmd_stop()
    if a.status:
        return cmd_status()
    return cmd_start(a.send)


if __name__ == "__main__":
    sys.exit(main())
