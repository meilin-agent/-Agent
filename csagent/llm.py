"""OpenAI 兼容 LLM 客户端（纯 urllib，无第三方依赖）。

设计要点：
1. 没有 API key 时 available=False，Agent 自动走抽取式，链路不中断。
2. 任何失败（超时/限流/格式错）都返回 error，由上层降级，绝不抛出打断轮询。
3. 只做一件事：把 messages 变成文本。不做业务判断。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class LLMResult:
    text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.text.strip())


def _load_env_file(path: str = ".env") -> None:
    """极简 .env 读取：只支持 KEY=VALUE，不覆盖已存在的环境变量。

    不引入 python-dotenv——这台机器装包会卡死。
    """
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


class LLMClient:
    """兼容 OpenAI /v1/chat/completions 的服务。

    配置方式（环境变量）：
      LLM_API_KEY   必填，没有则 available=False
      LLM_BASE_URL  默认 https://api.openai.com/v1
      LLM_MODEL     默认 gpt-4o-mini

    国内服务示例：
      LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
      LLM_MODEL=qwen-plus
    """

    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, timeout: float = 20.0,
                 max_retries: int = 1, load_dotenv: bool = True):
        if load_dotenv:
            _load_env_file()
        # 配置来源优先级：
        #   显式参数 > data/settings.json（界面可改）> 环境变量/.env > 默认值
        # 显式传 "" 表示强制禁用（测试/临时关闭用）
        from .config import load as _load_cfg
        cfg = _load_cfg()
        if api_key is not None:
            self.api_key = api_key
        else:
            self.api_key = cfg.get("llm_api_key") or ""
        self.base_url = (base_url or cfg.get("llm_base_url")
                         or "https://api.openai.com/v1").rstrip("/")
        self.model = model or cfg.get("llm_model") or "gpt-4o-mini"
        self.timeout = timeout
        self.max_retries = max_retries
        self.stats = {"calls": 0, "errors": 0, "prompt_tokens": 0,
                      "completion_tokens": 0, "last_error": ""}

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def chat(self, messages: list[dict], temperature: float = 0.2,
             max_tokens: int = 300) -> LLMResult:
        if not self.available:
            return LLMResult(error="no_api_key", model=self.model)

        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")

        last_err = ""
        for attempt in range(self.max_retries + 1):
            try:
                req = urllib.request.Request(
                    f"{self.base_url}/chat/completions", data=body, method="POST",
                    headers={"Content-Type": "application/json",
                             "Authorization": f"Bearer {self.api_key}"})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.stats["calls"] += 1
                usage = data.get("usage") or {}
                self.stats["prompt_tokens"] += usage.get("prompt_tokens", 0)
                self.stats["completion_tokens"] += usage.get("completion_tokens", 0)
                text = (data["choices"][0]["message"]["content"] or "").strip()
                if not text:
                    return LLMResult(error="empty_response", model=self.model)
                return LLMResult(text=text,
                                 prompt_tokens=usage.get("prompt_tokens", 0),
                                 completion_tokens=usage.get("completion_tokens", 0),
                                 model=self.model)
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "ignore")[:200]
                except Exception:
                    pass
                last_err = f"HTTP {e.code}: {detail}"
                # 认证/参数错误不重试
                if e.code in (400, 401, 403, 404):
                    break
            except Exception as e:
                last_err = f"{type(e).__name__}: {str(e)[:150]}"
            if attempt < self.max_retries:
                time.sleep(0.6 * (attempt + 1))

        self.stats["errors"] += 1
        self.stats["last_error"] = last_err
        return LLMResult(error=last_err, model=self.model)
