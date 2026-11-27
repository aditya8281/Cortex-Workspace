from __future__ import annotations

import logging
import time
from threading import Lock

from backend.app.core.redis import redis_cache

logger = logging.getLogger(__name__)

FAIL_PREFIX = "auth_fail:"
BLOCK_PREFIX = "auth_block:"

REDIS_AUTH_TIMEOUT = 3.0

# Thread-safe in-memory fallback for when Redis is unavailable
_mem_failures: dict[str, dict] = {}
_mem_blocks: dict[str, bool] = {}
_mem_lock = Lock()


async def record_login_failure(
    ip: str, username: str, max_attempts: int = 5, window_seconds: int = 300
) -> tuple[int, bool]:
    key = f"{FAIL_PREFIX}{ip}:{username}"
    # Try Redis first
    val = await redis_cache.get(key)
    if val is not None:
        val["count"] = val.get("count", 0) + 1
        await redis_cache.set(key, val, expire_seconds=window_seconds)
        blocked = val["count"] >= max_attempts
        if blocked:
            await redis_cache.set(f"{BLOCK_PREFIX}ip:{ip}", True, expire_seconds=window_seconds)
            await redis_cache.set(f"{BLOCK_PREFIX}user:{username}", True, expire_seconds=window_seconds)
        return val["count"], blocked

    # In-memory fallback (process-safe with threading.Lock)
    with _mem_lock:
        val = _mem_failures.get(key, {"count": 0, "first": time.time()})
        val["count"] = val.get("count", 0) + 1
        _mem_failures[key] = val
        blocked = val["count"] >= max_attempts
        if blocked:
            _mem_blocks[f"{BLOCK_PREFIX}ip:{ip}"] = True
            _mem_blocks[f"{BLOCK_PREFIX}user:{username}"] = True
        return val["count"], blocked


async def reset_login_failures(ip: str, username: str):
    key = f"{FAIL_PREFIX}{ip}:{username}"
    await redis_cache.delete(key)
    # Only clear user-specific block, not IP block — IP block prevents brute force
    await redis_cache.delete(f"{BLOCK_PREFIX}user:{username}")

    # Also clear in-memory fallback
    with _mem_lock:
        _mem_failures.pop(key, None)
        _mem_blocks.pop(f"{BLOCK_PREFIX}user:{username}", None)


async def is_blocked(ip: str, username: str) -> bool:
    ip_block = await redis_cache.get(f"{BLOCK_PREFIX}ip:{ip}")
    user_block = await redis_cache.get(f"{BLOCK_PREFIX}user:{username}")
    if ip_block is not None or user_block is not None:
        return bool(ip_block) or bool(user_block)

    # In-memory fallback
    with _mem_lock:
        return _mem_blocks.get(f"{BLOCK_PREFIX}ip:{ip}", False) or _mem_blocks.get(f"{BLOCK_PREFIX}user:{username}", False)
