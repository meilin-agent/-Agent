"""前端页面结构与初始化自检（静态分析，不需要浏览器）。

为什么需要这一套：
`web/page.py` 是单文件 SPA（约 1,200 行 JS/CSS/HTML），之前**零自检覆盖**。
2026-12 出过一次真实事故，表现是"窗口刚打开内容是空的，点一下别的页才出现"：

  (function initImport(){ … })();   // 定义时顺手执行了（IIFE）
  …
  initImport();                    // 末尾又调一次 → ReferenceError
  startAuto();                     // ← 被中断
  loadMonitor();                   // ← 被中断，首屏永远空白

这类问题不会被 HTTP 层自检发现（页面照样返回 200），也不容易靠肉眼看出。
本套用静态断言把它钉死：

1. 页面末尾显式调用的每个初始化函数，都必须**以具名函数定义过**，
   而不是 IIFE —— IIFE 调用时必然 ReferenceError。
2. `loaders` 映射里的每个名字都要有对应函数定义。
3. 页签数量、页面区块数量一致。
4. 每个 `$('xxx')` 引用的元素 id 都真实存在于 HTML 中。
"""
from __future__ import annotations

import re
import sys

from csagent.web.page import PAGE


def extract_js(html: str) -> str:
    m = re.search(r"<script>(.*?)</script>", html, re.S)
    return m.group(1) if m else ""


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    html = PAGE
    js = extract_js(html)
    ck("页面含 script 块", bool(js), f"{len(js)} 字符")

    # ---------------------------------------------------------- 1. IIFE 陷阱
    # 先剥掉注释再匹配，否则注释里写的示例代码会被误判成真实代码。
    js_nc = re.sub(r"//[^\n]*", "", js)
    js_nc = re.sub(r"/\*.*?\*/", "", js_nc, flags=re.S)
    # 形如 (function name(){ … })();  —— 定义即执行，末尾再调必 ReferenceError
    iife_names = set(re.findall(
        r"\(\s*function\s+(\w+)\s*\([^)]*\)\s*\{(?:[^{}]|\{[^{}]*\})*\}\s*\)\s*\(\s*\)", js_nc))
    ck("没有具名 IIFE（会被末尾调用撞上）", not iife_names,
       f"疑似 IIFE: {sorted(iife_names)}")

    # ---------------------------------------------------------- 2. 末尾初始化调用
    # 取脚本最后 40 行里的裸调用语句（形如 initXxx(); / loadXxx(); / startAuto();）
    tail_lines = [ln.strip() for ln in js.strip().splitlines()[-40:]]
    invoked = []
    for ln in tail_lines:
        m = re.match(r"^([a-zA-Z_$][\w$]*)\(\)\s*;\s*$", ln)
        if m:
            invoked.append(m.group(1))
    ck("末尾有显式初始化调用", len(invoked) >= 3, f"找到 {invoked}")

    # 每个被调用的函数都必须有具名定义
    defined = set(re.findall(r"(?:async\s+)?function\s+(\w+)\s*\(", js))
    missing = [n for n in invoked if n not in defined]
    ck("被调用的初始化函数都有定义", not missing,
       f"未定义: {missing}")

    # 关键三件：首屏必须自动加载与启用轮询
    for fn in ("startAuto", "loadMonitor"):
        ck(f"末尾调用了 {fn}", fn in invoked, f"实际: {invoked}")

    # ---------------------------------------------------------- 3. loaders 映射
    m = re.search(r"const loaders\s*=\s*\{(.*?)\};", js, re.S)
    ck("存在 loaders 映射", bool(m), "未找到")
    if m:
        # 只校验"指向具名函数"的项；空箭头 ()=>{} 是合法的空页签占位
        pairs = re.findall(r"(\w+)\s*:\s*([A-Za-z_$][\w$]*)\s*[,}]", m.group(1))
        undefined = [fn for _p, fn in pairs if fn not in defined]
        ck("loaders 里引用的函数都已定义", not undefined,
           f"未定义: {undefined}")
        keys = re.findall(r"(\w+)\s*:", m.group(1))
        ck("loaders 覆盖 9 个页签", len(keys) == 9, f"{len(keys)} 个: {keys}")

    # ---------------------------------------------------------- 4. 幂等保护
    # startAuto 必须 clearInterval，否则重复调用会叠加多个定时器
    sa = re.search(r"function startAuto\(\)\{(.*?)\n\}", js, re.S)
    ck("startAuto 内有 clearInterval", bool(sa and "clearInterval" in sa.group(1)),
       "缺 clearInterval 会导致定时器叠加")

    # ---------------------------------------------------------- 5. 页签与区块一致
    nav_pages = sorted(set(re.findall(r'data-page="(\w+)"', html)))
    body_pages = sorted(set(re.findall(r'id="page-(\w+)"', html)))
    ck("导航项数量 = 页面区块数量",
       len(nav_pages) == len(body_pages),
       f"导航 {len(nav_pages)} vs 区块 {len(body_pages)}")
    ck("导航与区块一一对应",
       nav_pages == body_pages,
       f"仅导航有: {set(nav_pages)-set(body_pages)}；"
       f"仅区块有: {set(body_pages)-set(nav_pages)}")

    # ---------------------------------------------------------- 6. DOM 引用完整性
    ids_in_html = set(re.findall(r'id="([\w-]+)"', html))
    ids_used = set(re.findall(r"\$\(\s*'([\w-]+)'\s*\)", js))
    missing_ids = sorted(ids_used - ids_in_html)
    ck("所有 $('id') 引用都存在对应元素", not missing_ids,
       f"缺失 id: {missing_ids[:8]}")

    # ---------------------------------------------------------- 7. 关键区块存在
    for rid in ("cards", "events", "beats", "outbox-list", "cat-list",
                "guard-list", "imp-drop"):
        ck(f"关键区块 #{rid} 存在", rid in ids_in_html,
           "缺失")

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
