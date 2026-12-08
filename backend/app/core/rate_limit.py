"""Fixed-window rate limiting backed by Redis."""

from redis.asyncio import Redis


class RateLimiter:
    def __init__(self, redis: Redis, *, prefix: str = "ratelimit") -> None:
        self._redis = redis
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> bool:
        """Record one attempt. Returns False once more than `limit` attempts fall in the window."""
        full_key = self._key(key)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(full_key)
            pipe.expire(full_key, window_seconds, nx=True)
            count, _ = await pipe.execute()
        return int(count) <= limit

    async def reset(self, key: str) -> None:
        await self._redis.delete(self._key(key))
