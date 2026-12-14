"""Embedder 工厂：自动选最好的可用向量方案。

优先级：
  1. Ollama 本地模型（bge-m3）—— 真语义、免费、数据不出机器
  2. OpenAI 兼容 API      —— 若配置了 EMBED_MODEL
  3. 哈希词袋            —— 兜底，无依赖但无语义

选谁由环境自动决定，调用方不用关心。
"""
from __future__ import annotations

import os

from .kb import HashingVectorizer

_state: dict = {"embedder": None, "kind": "hashing", "detail": ""}


def get_embedder(force: str | None = None):
    """返回 (embedder, kind, detail)。

    force: "ollama" | "api" | "hashing" | None（自动）
    """
    global _state
    if _state["embedder"] is not None and force is None:
        return _state["embedder"], _state["kind"], _state["detail"]

    want = force or os.getenv("EMBED_BACKEND", "").strip().lower()

    # 1) Ollama
    if want in ("", "ollama"):
        try:
            from .ollama_embed import OllamaEmbedder
            model = os.getenv("OLLAMA_EMBED_MODEL", "bge-m3")
            emb = OllamaEmbedder(model=model)
            if emb.available:
                kind, detail = "ollama", f"{model} @ 本地"
                if force is None:
                    _state.update(embedder=emb, kind=kind, detail=detail)
                return emb, kind, detail
        except Exception as e:
            if want == "ollama":
                raise RuntimeError(f"Ollama 不可用: {e}") from e

    # 2) 云端 API（未实现，保留分支位）
    # 说明：曾引用 kb.APIEmbedder，但该类从未实现，异常被吞掉导致静默降级。
    # 现在明确告知：想用云端向量请设 EMBED_BACKEND=ollama 或自行实现 APIEmbedder。
    if want == "api":
        raise RuntimeError(
            "云端向量服务（APIEmbedder）尚未实现。\n"
            "本地推荐：ollama + bge-m3（已内置支持）。")

    # 3) 哈希兜底
    emb = HashingVectorizer()
    kind, detail = "hashing", "512 维词袋（无语义）"
    if force is None:
        _state.update(embedder=emb, kind=kind, detail=detail)
    return emb, kind, detail


def reset() -> None:
    _state.update(embedder=None, kind="hashing", detail="")


def status() -> dict:
    emb, kind, detail = get_embedder()
    names = {
        "ollama": "本地语义模型",
        "api": "云端向量服务",
        "hashing": "哈希词袋（无语义）",
    }
    return {"kind": kind, "name": names.get(kind, kind),
            "detail": detail, "embedder": getattr(emb, "name", "")}
