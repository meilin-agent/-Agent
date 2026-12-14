"""DOM 发送层：把文本写进输入框并触发发送。

为什么通过 CDP 的 Runtime.evaluate 注入 JS，而不是 Input.dispatchKeyEvent：
- 中文输入法（IME）用按键事件根本打不出来
- 直接设 value 能绕过 IME，但 React 受控组件需要派发 input 事件才认
- 用 JS 一次做完，比模拟点击稳定得多

选择器全部配置化：换平台只改 config，不改代码。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from .client import CDPSession


@dataclass
class SenderSelectors:
    """发送相关的 DOM 选择器。

    真实值必须从浏览器里确认后填，不能猜。
    候选列表：按顺序尝试，第一个存在的即使用。
    """
    input_box: list[str] = field(default_factory=lambda: [
        "textarea", "[contenteditable='true']", "div[role='textbox']"])
    send_button: list[str] = field(default_factory=lambda: [
        "button[type='submit']", ".send-btn", "[class*='send']"])
    # 发送后用来确认成功的标志（可选）
    success_marker: str | None = None


# React 受控组件：只设 value 不派发事件，框架不会更新 state
_FILL_JS = r"""
(selectors, text) => {
  const pick = (sels) => {
    for (const s of sels) {
      const el = document.querySelector(s);
      if (el) return el;
    }
    return null;
  };
  const el = pick(selectors);
  if (!el) return {ok: false, error: 'input_not_found', tried: selectors};

  if ('value' in el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT')) {
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, text);
  } else {
    el.textContent = text;          // contenteditable
  }
  el.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
  el.dispatchEvent(new Event('change', {bubbles: true, composed: true}));
  el.focus();
  return {ok: true, tag: el.tagName, text: (el.value ?? el.textContent ?? '').slice(0, 60)};
}
"""

_CLICK_JS = r"""
(selectors) => {
  const pick = (sels) => {
    for (const s of sels) {
      const el = document.querySelector(s);
      if (el) return el;
    }
    return null;
  };
  const btn = pick(selectors);
  if (!btn) return {ok: false, error: 'button_not_found', tried: selectors};
  const disabled = btn.disabled || btn.getAttribute('aria-disabled') === 'true';
  if (disabled) return {ok: false, error: 'button_disabled'};
  btn.click();
  return {ok: true, tag: btn.tagName, cls: String(btn.className).slice(0, 60)};
}
"""


class DOMSender:
    """通过 CDP 驱动页面的发送器。"""

    def __init__(self, session: CDPSession, selectors: SenderSelectors | None = None):
        self.session = session
        self.sel = selectors or SenderSelectors()
        self.sent: list[dict] = []

    def _eval(self, expr: str, *args) -> dict:
        r = self.session.call("Runtime.evaluate", {
            "expression": f"({expr})({json.dumps(args[0], ensure_ascii=False)})"
                          if len(args) == 1 else
                          f"({expr})({json.dumps(list(args), ensure_ascii=False)})",
            "returnByValue": True,
            "awaitPromise": False,
        })
        result = r.get("result", {})
        if "value" in result:
            return result["value"] if isinstance(result["value"], dict) else {"ok": False}
        return {"ok": False, "error": "no_value", "raw": result}

    def send(self, session_id: str, text: str) -> dict:
        t0 = time.time()
        if not text.strip():
            return {"ok": False, "error": "empty_text"}

        filled = self._eval(_FILL_JS, self.sel.input_box, text)
        if not filled.get("ok"):
            return {"ok": False, "stage": "fill", **filled}

        # 给前端一点时间让发送按钮 enable
        time.sleep(0.15)

        clicked = self._eval(_CLICK_JS, self.sel.send_button)
        if not clicked.get("ok"):
            # 退回 Enter 键（很多客服输入框绑定了 Enter 发送）
            pressed = self._press_enter()
            if not pressed.get("ok"):
                return {"ok": False, "stage": "click",
                        "click": clicked, "enter": pressed}

        rec = {"session_id": session_id, "text": text, "ts": t0,
               "elapsed_ms": (time.time() - t0) * 1000, "fill": filled}
        self.sent.append(rec)
        return {"ok": True, "record": rec}

    def _press_enter(self) -> dict:
        r = self.session.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "Enter", "code": "Enter",
            "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
        })
        return {"ok": True, "result": r}


class SendVerifier:
    """发送回读校验：确认"点发送"真的变成了"消息出现"。

    为什么必须有这一步：
    - click() 返回成功 ≠ 消息发出去了（可能被风控拦、可能被前端校验拦住）
    - 只有从 WS 帧里读到自己刚发的那条，才算真成功
    - 而且能顺手拿到平台时间戳，让首响时长的测量是准的
    """

    def __init__(self, match_ratio: float = 0.8):
        self.match_ratio = match_ratio

    def wait_for_echo(self, expected_text: str, feed: list[dict],
                      timeout: float = 5.0, poll: float = 0.05) -> dict:
        """轮询已收集的帧，找一条内容与 expected_text 高度相似、方向为发送的消息。

        feed: [{"dir": "out"|"in", "text": ..., "ts": ..., "raw": ...}, ...]
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            for f in feed:
                if f.get("dir") != "out":
                    continue
                if self._similar(expected_text, f.get("text", "")):
                    return {"verified": True, "frame": f}
            time.sleep(poll)
        return {"verified": False, "reason": "echo_timeout"}

    def _similar(self, a: str, b: str) -> bool:
        """容错比较：前端可能把换行/空格/表情处理掉。"""
        if not a or not b:
            return False
        norm = lambda s: "".join(ch for ch in s if ch.strip())
        na, nb = norm(a), norm(b)
        if na in nb or nb in na:
            return True
        # 最长公共子序列比例（针对长文本被截断的情况）
        m, n = len(na), len(nb)
        if not m or not n:
            return False
        prev = [0] * (n + 1)
        for i in range(1, m + 1):
            cur = [0] * (n + 1)
            for j in range(1, n + 1):
                cur[j] = prev[j - 1] + 1 if na[i - 1] == nb[j - 1] else max(prev[j], cur[j - 1])
            prev = cur
        return prev[n] / min(m, n) >= self.match_ratio
