"""Atomic one-use challenges and fixed-window counters in the management Redis."""

import hmac
import math
from collections.abc import Awaitable
from typing import Literal, cast
from uuid import uuid4

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app.core.config import Settings

Purpose = Literal["login", "register"]

# A stale ID must not remove the challenge that superseded it.
_CONSUME = """
local current = redis.call('GET', KEYS[1])
if not current or string.sub(current, 1, 37) ~= ARGV[1] .. ':' then
    return false
end
redis.call('DEL', KEYS[1])
return string.sub(current, 38)
"""

_HIT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
if count > tonumber(ARGV[1]) then
    return math.max(1, redis.call('PTTL', KEYS[1]))
end
return 0
"""

_BLOCKED = """
local count = redis.call('GET', KEYS[1])
if count and tonumber(count) >= tonumber(ARGV[1]) then
    return math.max(1, redis.call('PTTL', KEYS[1]))
end
return 0
"""


def open_redis(settings: Settings) -> Redis | None:
    if settings.redis_url is None:
        return None
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=settings.redis_timeout,
        socket_timeout=settings.redis_timeout,
        max_connections=32,
        # Replaying a write after a timeout could double count or spend a new attempt.
        retry=Retry(NoBackoff(), 0),
    )


def _digest(secret: bytes, value: str) -> str:
    return hmac.digest(secret, value.encode("utf-8"), "sha256").hex()


class RedisGuard:
    def __init__(self, client: Redis, settings: Settings) -> None:
        if settings.captcha_secret is None or settings.rate_limit_secret is None:
            raise ValueError("Missing captcha settings")
        self._client = client
        self._prefix = f"pr:{settings.app_env}:admin:"
        self._captcha = settings.captcha_secret.get_secret_value().encode()
        self._rate = settings.rate_limit_secret.get_secret_value().encode()
        self._ttl = settings.captcha_ttl_seconds

    def _key(self, purpose: Purpose, binding: str) -> str:
        return f"{self._prefix}captcha:{purpose}:{_digest(self._captcha, binding)}"

    def _answer(self, key: str, challenge: str, code: str) -> str:
        return _digest(self._captcha, f"{key}:{challenge}:{code.upper()}")

    async def issue(self, purpose: Purpose, binding: str, code: str) -> str:
        key = self._key(purpose, binding)
        challenge = str(uuid4())
        answer = self._answer(key, challenge, code)
        await self._client.set(key, f"{challenge}:{answer}", ex=self._ttl)
        return challenge

    async def consume(self, purpose: Purpose, binding: str, challenge: str, code: str) -> bool:
        key = self._key(purpose, binding)
        # redis-py shares the EVAL signature with the sync client. Lua results vary by script.
        stored = await cast(Awaitable[object], self._client.eval(_CONSUME, 1, key, challenge))
        if not isinstance(stored, bytes) or not code.isascii() or len(code) != 5:
            return False
        return hmac.compare_digest(stored, self._answer(key, challenge, code).encode())

    async def hit(self, scope: str, subject: str, limit: int, window: int) -> int:
        """Return zero if allowed or positive retry seconds when blocked."""
        key = f"{self._prefix}rate:{scope}:{_digest(self._rate, subject)}"
        return await self._increment(key, limit, window)

    async def _increment(self, key: str, limit: int, window: int) -> int:
        remaining_ms = await cast(Awaitable[int], self._client.eval(_HIT, 1, key, limit, window))
        return math.ceil(remaining_ms / 1000)

    def _failures(self, username: str, source: str) -> str:
        digest = _digest(self._rate, f"{username}:{source}")
        return f"{self._prefix}fail:login:{digest}"

    async def login_delay(self, username: str, source: str, limit: int) -> int:
        key = self._failures(username, source)
        remaining = await cast(Awaitable[int], self._client.eval(_BLOCKED, 1, key, limit))
        return math.ceil(remaining / 1000)

    async def login_failed(self, username: str, source: str, limit: int, window: int) -> int:
        return await self._increment(self._failures(username, source), limit, window)

    async def login_succeeded(self, username: str, source: str) -> None:
        await self._client.delete(self._failures(username, source))
