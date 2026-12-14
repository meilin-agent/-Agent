"""一键启动：环境检查 → 独立 Chrome → 客户端 + 轮询。

设计要点：
1. 用**独立 profile 的 Chrome 实例**，不干扰用户日常浏览器。
   profile 固定为 %USERPROFILE%\\pdd-chrome-profile，登录一次长期有效。
2. 所有检查都给出可读的结论，不静默失败。
3. 已经启动的部分直接复用，不重复起。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------- 输出编码
#
# 为什么需要这段：一键启动走 pythonw（无控制台），stdout 是 GBK 编码，
# 打印 "✓" 这类非 GBK 字符会抛 UnicodeEncodeError 直接把启动打断。
# boot.py 里虽然有 reconfigure，但 pythonw 下没有真实 stdout，会静默失败。
#
# 处理原则：能在终端里显示就显示符号，显示不了就退化成 ASCII，
# 绝不因为"打不出来"而中断启动。

_MARKS_CMD = {"ok": "✓", "bad": "✗", "warn": "⚠"}
_MARKS_ASCII = {"ok": "[OK]", "bad": "[FAIL]", "warn": "[WARN]"}


def _stdout_can(encoding_test: str) -> bool:
    """探测当前 stdout 能否编码某个字符。"""
    try:
        enc = (getattr(sys.stdout, "encoding", None) or "").lower()
        if not enc:
            return False
        encoding_test.encode(enc)
        return True
    except Exception:
        return False


_USE_SYMBOLS: bool | None = None


def _mark(kind: str) -> str:
    """返回一个当前终端能显示的标记符号。"""
    global _USE_SYMBOLS
    if _USE_SYMBOLS is None:
        _USE_SYMBOLS = _stdout_can("✓")
    return _MARKS_CMD[kind] if _USE_SYMBOLS else _MARKS_ASCII[kind]


def _say(msg: str) -> None:
    """安全打印：任何编码问题都退化成可写内容，不抛异常。"""
    try:
        print(msg)
    except (UnicodeEncodeError, UnicodeError, ValueError):
        try:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(msg.encode(enc, errors="replace").decode(enc, errors="replace"))
        except Exception:
            pass
    except Exception:
        pass


def _line(kind: str, msg: str) -> None:
    _say(f"   {_mark(kind)} {msg}")

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]

PROFILE = os.path.join(os.path.expanduser("~"), "pdd-chrome-profile")
KEFU_URL = "https://mms.pinduoduo.com/chat-merchant/index.html#/"
DEBUG_PORT = 9222


def find_browser() -> str | None:
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def port_open(port: int, path: str = "/json/version") -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2):
            return True
    except Exception:
        return False


def ensure_chrome() -> tuple[bool, str]:
    """确保有一个带调试端口的独立 Chrome 在跑。"""
    if port_open(DEBUG_PORT):
        return True, "调试端口已就绪"

    exe = find_browser()
    if not exe:
        return False, "未找到 Chrome 或 Edge，请先安装"

    os.makedirs(PROFILE, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={DEBUG_PORT}",
        "--remote-allow-origins=*",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        KEFU_URL,
    ]
    try:
        subprocess.Popen(
            args,
            creationflags=(0x00000008 | 0x00000200 | 0x08000000),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        return False, f"启动浏览器失败：{e}"

    for _ in range(60):
        time.sleep(0.5)
        if port_open(DEBUG_PORT):
            return True, "独立浏览器已启动"
    return False, "浏览器启动了但调试端口没通（可能被安全软件拦截）"


def check_kefu_page() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{DEBUG_PORT}/json/list", timeout=3) as r:
            pages = json.loads(r.read())
    except Exception:
        return False, "读不到浏览器标签页"
    for p in pages:
        if p.get("type") == "page" and "chat-merchant" in p.get("url", ""):
            return True, "客服工作台已打开"
    return False, ("客服工作台未打开。请在浏览器里：商家后台 → 右下角「客服」→「使用网页版客服平台」")


def check_ollama() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2):
            return True, "Ollama 运行中（语义检索可用）"
    except Exception:
        return False, "Ollama 未运行 → 语义检索降级为关键词模式"


def check_llm() -> tuple[bool, str]:
    try:
        from .config import load
        c = load()
        if c.get("llm_api_key"):
            return True, f"大模型已配置（{c.get('llm_model')}）"
        return False, "未配置 API Key → 请在客户端「设置」里填写"
    except Exception as e:
        return False, f"读取配置失败：{e}"


# 运行必需的第三方包：(import 名, pip 包名, 用途)
REQUIRED_PACKAGES = [
    ("webview", "pywebview", "桌面窗口"),
    ("openpyxl", "openpyxl", "读取 Excel 商品表"),
]


def _missing_packages() -> list[tuple[str, str, str]]:
    import importlib
    out = []
    for mod, pkg, why in REQUIRED_PACKAGES:
        try:
            importlib.import_module(mod)
        except Exception:
            out.append((mod, pkg, why))
    return out


def ensure_dependencies(auto_install: bool = True) -> tuple[bool, str]:
    """确保桌面窗口所需的第三方包存在，缺了就装。

    为什么值得自愈：双击启动的用户不该懂 pip。
    缺一个包就让整个一键启动失败，是最伤体验的失败方式。
    """
    missing = _missing_packages()
    if not missing:
        return True, "依赖齐全"

    names = "、".join(f"{pkg}（{why}）" for _mod, pkg, why in missing)
    if not auto_install:
        return False, f"缺少 {names}。请先执行：pip install " + " ".join(
            pkg for _m, pkg, _w in missing)

    # 用当前解释器装，保证装进的就是等下要用的那个环境
    pkgs = [pkg for _m, pkg, _w in missing]
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
             "-q", *pkgs],
            capture_output=True, text=True, timeout=300,
        )
    except Exception as e:
        return False, f"自动安装 {names} 失败：{str(e)[:80]}"

    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
        return False, f"自动安装失败：{tail[0][:120]}"

    # 装完再验一次，不轻信 pip 的返回码
    still = _missing_packages()
    if still:
        return False, "安装后仍缺少：" + "、".join(p for _m, p, _w in still)
    return True, f"已自动安装 {'、'.join(pkgs)}"


def _tail_log(name: str, lines: int = 6) -> str:
    """读日志尾部，用于把失败原因翻译成人话。"""
    try:
        with open(os.path.join("logs", f"{name}.log"), encoding="utf-8",
                  errors="replace") as f:
            tail = f.read().splitlines()[-lines:]
        return " ".join(x.strip() for x in tail if x.strip())
    except Exception:
        return ""


def _client_failure_hint() -> str:
    t = _tail_log("client") + _tail_log("desktop")
    if "pywebview" in t or "webview" in t:
        return "缺少 pywebview"
    if "Address already in use" in t or "10048" in t:
        return "端口 8765 被占用，请先双击 stop.bat"
    if "ModuleNotFoundError" in t:
        import re as _re
        m = _re.search(r"ModuleNotFoundError: No module named '([^']+)'", t)
        return f"缺少依赖 {m.group(1)}" if m else "缺少依赖"
    return "原因不明"


def _poller_failure_hint() -> str:
    t = _tail_log("poller")
    if "9222" in t or "无法连接浏览器" in t:
        return "连不上浏览器调试端口 9222"
    if "ModuleNotFoundError" in t:
        import re as _re
        m = _re.search(r"ModuleNotFoundError: No module named '([^']+)'", t)
        return f"缺少依赖 {m.group(1)}" if m else "缺少依赖"
    return "原因不明"


def _load_launcher():
    """加载 tools/launch.py（它不在包里，按文件加载）。"""
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "tools", "launch.py")
    spec = importlib.util.spec_from_file_location("agent_launch", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _client_alive() -> bool:
    """客户端进程是否真的活着（不能只看端口，进程可能已退出但端口还没释放）。"""
    L = _load_launcher()
    pids = L._read_pids()
    pid = pids.get("client") or pids.get("dashboard")
    if not pid:
        return False
    return L._alive(pid)


def _poller_alive() -> bool:
    L = _load_launcher()
    pids = L._read_pids()
    pid = pids.get("poller")
    return bool(pid) and L._alive(pid)


def ensure_services(send: bool = True, mode: str = "dock") -> tuple[bool, str]:
    """确保客户端窗口 + 轮询都在运行。

    mode 默认 dock：一键启动的定位是"挂在客服工作台旁边看一眼"，
    不是全屏管理台。要改大窗就在客户端里切形态，或手动 app.py --mode full。
    """
    L = _load_launcher()
    client_ok = _client_alive()
    poll_ok = _poller_alive()

    if client_ok and poll_ok:
        return True, "客户端与轮询均已在运行"

    notes = []
    pids = L._read_pids()

    if not client_ok:
        # 客户端窗口必须由 app.py 启动（pywebview 窗口）
        pid = L.spawn("client", ["app.py", "--port", "8765", "--mode", mode])
        if not pid:
            return False, "客户端进程拉不起来，请查看 logs/client.log"
        # 必须把 PID 写回文件：存活判定完全依赖它，
        # 不写就会在下方被误判成"启动失败"（窗口其实已经开了）。
        pids["client"] = pid
        L._write_pids(pids)
        notes.append("客户端已启动")
        # 等端口就绪，但不等太久 —— pywebview 初始化可能要几秒
        for _ in range(50):
            time.sleep(0.3)
            if port_open(8765, "/health"):
                break

    if not poll_ok:
        args = ["tools/poll.py"] + (["--send"] if send else [])
        pid = L.spawn("poller", args)
        if not pid:
            return False, "轮询进程拉不起来，请查看 logs/poller.log"
        pids["poller"] = pid
        L._write_pids(pids)
        notes.append("轮询已启动")
        # 轮询要先连浏览器（最长十几秒），给一点时间再判定
        for _ in range(20):
            time.sleep(0.3)
            if _poller_alive():
                break

    time.sleep(1.0)
    client_ok = _client_alive()
    poll_ok = _poller_alive()
    if client_ok and poll_ok:
        return True, "、".join(notes) if notes else "服务已启动"
    if not client_ok:
        hint = _client_failure_hint()
        return False, f"客户端窗口启动失败（{hint}），请查看 logs/client.log"
    hint = _poller_failure_hint()
    return False, f"轮询启动失败（{hint}），请查看 logs/poller.log"


def run(send: bool = True, open_client: bool = True,
        mode: str = "dock") -> int:
    _say("=" * 62)
    _say("  客服 Agent 一键启动")
    _say("=" * 62)
    results = []

    _say("\n[1/6] 运行依赖…")
    ok, msg = ensure_dependencies()
    _line("ok" if ok else "bad", msg)
    results.append(ok)
    if not ok:
        return _finish(results)

    _say("\n[2/6] 浏览器…")
    ok, msg = ensure_chrome()
    _line("ok" if ok else "bad", msg)
    results.append(ok)
    if not ok:
        return _finish(results)

    _say("\n[3/6] 客服工作台…")
    ok, msg = check_kefu_page()
    _line("ok" if ok else "warn", msg)
    if not ok:
        _say("\n   请先在浏览器里打开客服工作台，然后重新运行本程序。")
        return _finish(results + [False])

    _say("\n[4/6] 语义检索…")
    ok, msg = check_ollama()
    _line("ok" if ok else "warn", msg)

    _say("\n[5/6] 大模型…")
    ok, msg = check_llm()
    _line("ok" if ok else "warn", msg)

    _say("\n[6/6] 后台服务…")
    ok, msg = ensure_services(send, mode)
    _line("ok" if ok else "bad", msg)
    results.append(ok)

    if ok and open_client:
        _say("\n   客户端已在后台启动，请查看任务栏「客服 Agent 控制台」")

    return _finish(results)


def _finish(results: list[bool]) -> int:
    _say("\n" + "=" * 62)
    if all(results):
        _say("  启动完成")
        _say("  客户端界面：任务栏「客服 Agent 控制台」")
        _say("  接口与页面：http://127.0.0.1:8765")
        _say("  日志：logs/poller.log")
        _say("  停止：双击 stop.bat")
    else:
        _say("  启动未完成，请按上面的提示处理")
    _say("=" * 62)
    return 0 if all(results) else 1
