"""用 Ollama 本地模型做 embedding。

优势：
- 完全本地，数据不出机器
- 免费
- bge-m3 中英文都支持

注意：首次调用会加载模型（约 7 秒），之后 70-100ms/条。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request


class OllamaEmbedder:
    def __init__(self, model: str = "bge-m3",
                 base_url: str = "http://127.0.0.1:11434",
                 timeout: float = 60.0,
                 cache_path: str = "data/embed_cache.json"):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.name = f"ollama-{model}"
        self.cache_path = cache_path
        self._lock = threading.Lock()
        self._cache: dict[str, list[float]] = {}
        self._dirty = False
        self._load_disk_cache()
        self.stats = {"calls": 0, "cache_hits": 0, "errors": 0, "last_error": ""}

    def _load_disk_cache(self) -> None:
        """从磁盘加载向量缓存。知识库不变时重启不用重算。"""
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._cache = {k: v for k, v in data.items() if isinstance(v, list)}
        except Exception:
            pass

    def save_cache(self) -> None:
        if not self._dirty:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_path) or ".", exist_ok=True)
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(self._cache, f)
            self._dirty = False
        except Exception:
            pass

    @property
    def available(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=2) as r:
                return r.status == 200
        except Exception:
            return False

    def _embed_one(self, text: str) -> list[float]:
        with self._lock:
            if text in self._cache:
                self.stats["cache_hits"] += 1
                return self._cache[text]
        req = urllib.request.Request(
            f"{self.base_url}/api/embeddings",
            data=json.dumps({"model": self.model, "prompt": text}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            d = json.loads(r.read())
        v = d.get("embedding") or []
        if not v:
            raise RuntimeError(f"Ollama 返回空向量: {d}")
        # 必须 L2 归一化：下游 cosine_norm 只做点积，假设输入已归一化。
        # 不归一化的话点积会是几百的量级，所有阈值判断都会失效。
        import math
        n = math.sqrt(sum(x * x for x in v))
        if n > 0:
            v = [x / n for x in v]
        with self._lock:
            self._cache[text] = v
            self._dirty = True
            self.stats["calls"] += 1
        return v

    def embed(self, text: str) -> list[float]:
        try:
            return self._embed_one(text)
        except Exception as e:
            self.stats["errors"] += 1
            self.stats["last_error"] = str(e)[:120]
            raise

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            out.append(self.embed(t))
        self.save_cache()
        return out
