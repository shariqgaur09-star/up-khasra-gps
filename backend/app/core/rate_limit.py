"""Fixed-window rate limiter backed by Redis.

Fails *closed*: if Redis is unavailable, sensitive operations (login, upload) are
refused with 503 rather than allowed without limits.
"""

import redis
import structlog

from app.core.errors import RateLimitedError, ServiceUnavailableError

logger = structlog.get_logger(__name__)

KEY_PREFIX = "ratelimit:"


class RateLimiter:
    def __init__(self, client: "redis.Redis") -> None:
        self._client = client

    def hit(self, scope: str, identity: str, limit: int, window_s: int) -> None:
        """Count one request; raise RateLimitedError if the window's limit is exceeded."""
        key = f"{KEY_PREFIX}{scope}:{identity}"
        try:
            pipe = self._client.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_s, nx=True)
            pipe.ttl(key)
            count, _, ttl = pipe.execute()
        except redis.RedisError as exc:
            logger.error("rate_limiter_unavailable", scope=scope, error=str(exc))
            raise ServiceUnavailableError("Rate limiter unavailable; try again later") from exc
        if int(count) > limit:
            retry_after = max(int(ttl), 1)
            raise RateLimitedError("Too many requests; try again later", retry_after)
