import os
import time
from typing import Optional

from fastapi import HTTPException, Request

from app.cache import redis_client

RATE_LIMIT_MAX = int(os.environ.get("RATE_LIMIT_MAX", "20"))
RATE_LIMIT_WINDOW = int(os.environ.get("RATE_LIMIT_WINDOW", "60"))


def check_rate_limit(
    request: Request, bucket: str, max_requests: Optional[int] = None
) -> None:
    limit = max_requests if max_requests is not None else RATE_LIMIT_MAX
    client_ip = request.client.host if request.client else "unknown"
    window = int(time.time()) // RATE_LIMIT_WINDOW
    key = f"mathai:ratelimit:{bucket}:{client_ip}:{window}"

    try:
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, RATE_LIMIT_WINDOW)
    except Exception:
        return  # fail-open bila Redis mati (keputusan sadar Module 28)

    if count > limit:
        raise HTTPException(
            status_code=429,
            detail=f"Terlalu banyak request. Coba lagi dalam {RATE_LIMIT_WINDOW} detik.",
        )
