# app/cache.py
import hashlib
import os
from typing import Optional

import redis

REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "3600"))

redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def _answer_key(question: str, role: str, search_method: str, use_reranking: bool) -> str:
    raw = f"{question}|{role}|{search_method}|{use_reranking}"
    digest = hashlib.sha256(raw.encode()).hexdigest()
    return f"mathai:answer:{digest}"


def get_cached_answer(
    question: str, role: str, search_method: str, use_reranking: bool
) -> Optional[str]:
    try:
        return redis_client.get(_answer_key(question, role, search_method, use_reranking))
    except redis.RedisError:
        return None


def set_cached_answer(
    question: str, role: str, search_method: str, use_reranking: bool, answer: str
) -> None:
    try:
        redis_client.setex(
            _answer_key(question, role, search_method, use_reranking),
            CACHE_TTL_SECONDS,
            answer,
        )
    except redis.RedisError:
        pass


def invalidate_answer_cache() -> int:
    """Hapus semua cache jawaban. Dipanggil worker setelah dokumen baru selesai di-ingest."""
    try:
        keys = list(redis_client.scan_iter(match="mathai:answer:*", count=100))
        if keys:
            redis_client.delete(*keys)
        return len(keys)
    except redis.RedisError:
        return 0