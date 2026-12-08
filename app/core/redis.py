import hashlib
import json
import time
from uuid import UUID, uuid4
from fastapi import HTTPException, status
import redis.asyncio as redis

from app.core.config import settings

redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)

CACHE_TTL_SECONDS = 3600  # 1 hour
RATE_LIMIT_MAX_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60


async def get_org_doc_version(org_id: UUID) -> int:
    """Returns current document version for an org; increments whenever a new doc is uploaded."""
    version = await redis_client.get(f"rag:org_version:{org_id}")
    return int(version) if version else 1


async def bump_org_doc_version(org_id: UUID) -> None:
    """Invalidates all previous RAG caches for this org without expensive KEYS scans."""
    await redis_client.incr(f"rag:org_version:{org_id}")


def build_rag_cache_key(org_id: UUID, doc_version: int, question: str, top_k: int) -> str:
    normalized = f"{question.strip().lower()}|k={top_k}"
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    return f"rag:cache:{org_id}:v{doc_version}:{digest}"


async def get_cached_rag_response(cache_key: str) -> dict | None:
    raw = await redis_client.get(cache_key)
    return json.loads(raw) if raw else None


async def set_cached_rag_response(cache_key: str, payload: dict) -> None:
    await redis_client.setex(cache_key, CACHE_TTL_SECONDS, json.dumps(payload, default=str))


async def enforce_sliding_window_rate_limit(org_id: UUID, user_id: UUID) -> None:
    """Sliding-window rate limiter using a Redis Sorted Set (ZSET).

    We add this request first, then count. If we are over the limit, we remove the request we
    just added, so rejected requests do NOT count against the user. Adding before counting
    also means two simultaneous requests cannot both slip in under the limit.
    """
    key = f"rag:ratelimit:{org_id}:{user_id}"
    now = time.time()
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    member = f"{now}:{uuid4().hex}"  # unique, so two requests in the same instant don't collide

    pipe = redis_client.pipeline()
    pipe.zremrangebyscore(key, 0, window_start)
    pipe.zadd(key, {member: now})
    pipe.zcard(key)
    pipe.expire(key, RATE_LIMIT_WINDOW_SECONDS)
    results = await pipe.execute()

    current_count = results[2]
    if current_count > RATE_LIMIT_MAX_REQUESTS:
        await redis_client.zrem(key, member)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded: max {RATE_LIMIT_MAX_REQUESTS} questions per {RATE_LIMIT_WINDOW_SECONDS}s.",
            headers={"Retry-After": str(RATE_LIMIT_WINDOW_SECONDS)},
        )
