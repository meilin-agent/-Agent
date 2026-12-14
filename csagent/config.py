"""统一配置：界面可改的配置存 data/settings.json。

优先级（从高到低）：
  1. data/settings.json    ← 客户端界面写入
  2. 环境变量 / .env        ← 手动配置或部署时注入

这样商家在界面上填完 key 就能用，不用去找 .env 文件。
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

SETTINGS_FILE = "data/settings.json"

DEFAULTS: dict[str, Any] = {
    # 大模型
    "llm_api_key": "",
    "llm_base_url": "https://api.openai.com/v1",
    "llm_model": "gpt-4o-mini",
    # 运行参数
    "poll_interval": 1.0,
    "idle_interval": 5.0,
    "min_confidence": 0.45,
    "min_signal": 0.25,
    "auto_reply_enabled": True,
    # 知识库导入
    "kb_import_use_llm": True,
    # ---- 发送闸门（半自动 / 全自动）
    # 默认 False：生成草稿等人工确认。自动发送是要显式开启的能力，
    # 因为客服答错的代价远大于慢几分钟。
    "auto_send": False,
    "auto_send_min_confidence": 0.55,
    "conv_cooldown_sec": 8,
    "rate_per_min": 6,
    "daily_limit": 500,
    "max_reply_chars": 480,
    # ---- 人机协同
    "ai_intro_enabled": True,
    "ai_intro_text": "【AI智能客服】您好，我是店铺AI客服，如需人工服务请回复「转人工」。",
    "handoff_ack_text": "亲您好，已为您呼叫人工客服，请稍等片刻，马上由真人客服为您接待～",
}

_lock = threading.RLock()
_cache: dict[str, Any] | None = None


def _read_file() -> dict:
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def load() -> dict:
    """读取当前生效的配置（文件值 + 环境变量回退）。"""
    global _cache
    with _lock:
        if _cache is not None:
            return dict(_cache)
        data = {**DEFAULTS, **_read_file()}

        # 环境变量回退：文件里没填的才用环境变量
        if not data.get("llm_api_key"):
            data["llm_api_key"] = (os.getenv("LLM_API_KEY")
                                   or os.getenv("OPENAI_API_KEY") or "")
        if not data.get("llm_base_url") or data["llm_base_url"] == DEFAULTS["llm_base_url"]:
            data["llm_base_url"] = (os.getenv("LLM_BASE_URL")
                                    or DEFAULTS["llm_base_url"])
        if not data.get("llm_model") or data["llm_model"] == DEFAULTS["llm_model"]:
            data["llm_model"] = os.getenv("LLM_MODEL") or DEFAULTS["llm_model"]

        _cache = data
        return dict(data)


def save(patch: dict) -> dict:
    """保存配置。只接受已知字段，非法值忽略。"""
    global _cache
    with _lock:
        cur = _read_file()
        for k, v in (patch or {}).items():
            if k not in DEFAULTS:
                continue
            # 类型规整
            default = DEFAULTS[k]
            if isinstance(default, bool):
                cur[k] = bool(v)
            elif isinstance(default, float):
                try:
                    cur[k] = float(v)
                except (TypeError, ValueError):
                    continue
            elif isinstance(default, int):
                try:
                    cur[k] = int(v)
                except (TypeError, ValueError):
                    continue
            else:
                cur[k] = "" if v is None else str(v).strip()
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
        _cache = None      # 让下次 load 重新计算
        return load()


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def mask_key(key: str) -> str:
    """脱敏显示：只保留前 6 位和后 4 位。"""
    if not key:
        return ""
    if len(key) <= 12:
        return key[:3] + "***"
    return f"{key[:6]}…{key[-4:]}"
