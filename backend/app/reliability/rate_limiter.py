"""Redis-backed fixed-window rate limiter with configurable failure policy."""

from dataclasses import dataclass
import math
import time
from typing import Any

from fastapi import Request
import redis.asyncio as redis_async
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError, ServiceUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

_RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("TTL", KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitResult:
    """Rate limit evaluation metadata for HTTP response headers."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    bypassed: bool = False

    def to_headers(self) -> dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(max(1, self.reset_seconds)),
        }


def extract_client_identifier(request: Request) -> str:
    """Extract a sanitized client identifier without exposing credentials."""
    client_header = request.headers.get("X-Client-ID")
    if client_header and client_header.strip():
        return client_header.strip()[:64]
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for and forwarded_for.strip():
        return forwarded_for.split(",", 1)[0].strip()[:64]
    if request.client and request.client.host:
        return request.client.host[:64]
    return "anonymous"


class RedisRateLimiter:
    """Fixed-window Redis rate limiter using intelliroute:ratelimit:{client_id}:{window}."""

    def __init__(
        self,
        settings: Settings,
        *,
        redis_client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._injected_client = redis_client

    def _create_client(self) -> redis_async.Redis:
        return redis_async.from_url(
            self._settings.redis_url,
            socket_connect_timeout=self._settings.healthcheck_timeout_seconds,
            socket_timeout=self._settings.healthcheck_timeout_seconds,
            decode_responses=True,
        )

    async def check(self, client_id: str) -> RateLimitResult:
        """Increment and evaluate the client's request window counter."""
        limit = self._settings.rate_limit_requests
        window_seconds = self._settings.rate_limit_window_seconds

        if not self._settings.rate_limit_enabled:
            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=limit,
                reset_seconds=window_seconds,
                bypassed=True,
            )

        bucket = int(time.time() // window_seconds)
        key = f"intelliroute:ratelimit:{client_id}:{bucket}"

        client = self._injected_client or self._create_client()
        owns_client = self._injected_client is None
        try:
            raw_res = await client.eval(_RATE_LIMIT_LUA, 1, key, window_seconds)
            count = int(raw_res[0])
            ttl = int(raw_res[1])
            reset_seconds = ttl if ttl > 0 else window_seconds
            remaining = max(0, limit - count)
            allowed = count <= limit

            if not allowed:
                logger.warning(
                    "Rate limit exceeded",
                    extra={
                        "client_id": client_id,
                        "limit": limit,
                        "window_seconds": window_seconds,
                        "current_count": count,
                        "retry_after_seconds": reset_seconds,
                    },
                )
                raise RateLimitExceededError(
                    "Rate limit exceeded. Please retry after the reset window.",
                    retry_after_seconds=reset_seconds,
                    details={
                        "limit": limit,
                        "window_seconds": window_seconds,
                        "retry_after_seconds": reset_seconds,
                    },
                    headers={
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": str(reset_seconds),
                    },
                )

            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=remaining,
                reset_seconds=reset_seconds,
            )
        except RateLimitExceededError:
            raise
        except (RedisError, OSError, TimeoutError, ValueError) as exc:
            mode = self._settings.rate_limit_failure_mode
            if mode == "fail_closed":
                logger.error(
                    "Rate limiter unavailable; rejecting request under fail_closed policy",
                    extra={"error_type": type(exc).__name__, "failure_mode": mode},
                )
                raise ServiceUnavailableError(
                    "Rate limiting service is temporarily unavailable.",
                    details={"policy": "fail_closed"},
                ) from exc

            logger.warning(
                "Rate limiter unavailable; allowing request under fail_open policy",
                extra={"error_type": type(exc).__name__, "failure_mode": mode},
            )
            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=limit,
                reset_seconds=math.ceil(window_seconds),
                bypassed=True,
            )
        finally:
            if owns_client:
                try:
                    await client.aclose()
                except Exception:
                    pass
