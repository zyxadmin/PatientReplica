"""Shared per-source admission and compare-and-set for the latest connection test."""

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import cast
from uuid import uuid4

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.exceptions import ApplicationError
from app.modules.literature.gateway import rate_error
from app.modules.literature.source_schema import ConnectionResult, SourceDetail

LIFETIME = 900
# Atomic admission across workers. A denied request never replaces an active attempt.
_START = """
local wait=redis.call('PTTL',KEYS[1])
if wait >= 0 then return math.max(1,wait) end
redis.call('SET',KEYS[1],'1','PX',1000)
if KEYS[2] then redis.call('SET',KEYS[2],ARGV[1],'EX',ARGV[2]) end
return 0
"""
_FINISH = """
if redis.call('GET',KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET',KEYS[1],ARGV[2],'EX',ARGV[3])
return 1
"""
_BACKOFF = """
if redis.call('PTTL',KEYS[1]) < tonumber(ARGV[1]) then
    redis.call('SET',KEYS[1],'1','PX',ARGV[1])
end
return 1
"""


def unavailable() -> ApplicationError:
    return ApplicationError(503, "SOURCE_STATE_UNAVAILABLE", "测试记录或限频服务不可用")


@dataclass(frozen=True)
class SourceState:
    redis: Redis | None
    source_id: int
    version: int
    base: str

    @property
    def limit(self) -> str:
        return f"literature:{{{self.source_id}}}:rate"

    @property
    def key(self) -> str:
        target = sha256(self.base.encode()).hexdigest()
        return f"literature:{{{self.source_id}}}:test:{self.version}:{target}"

    async def _run(self, script: str, keys: list[str], *args: str | int) -> int:
        if self.redis is None:
            raise unavailable()
        try:
            result = self.redis.eval(script, len(keys), *keys, *args)
            return await cast(Awaitable[int], result)
        except (RedisError, OSError, TimeoutError, ValueError, TypeError):
            raise unavailable() from None

    async def start(self) -> str:
        token = "pending:" + uuid4().hex
        wait = await self._run(_START, [self.limit, self.key], token, LIFETIME)
        if wait:
            raise rate_error((wait + 999) // 1000)
        return token

    async def admit_search(self) -> None:
        wait = await self._run(_START, [self.limit])
        if wait:
            raise rate_error((wait + 999) // 1000)

    async def finish(self, token: str, result: ConnectionResult) -> bool:
        return bool(await self._run(_FINISH, [self.key], token, result.model_dump_json(), LIFETIME))

    async def backoff(self, seconds: int) -> None:
        await self._run(_BACKOFF, [self.limit], seconds * 1000)

    async def annotate(self, detail: SourceDetail) -> None:
        detail.last_test = None
        detail.test_state = "unavailable"
        if self.redis is None:
            return
        try:
            raw = await self.redis.get(self.key)
            if raw is None:
                detail.test_state = "untested"
                return
            if isinstance(raw, bytes):
                raw = raw.decode()
            if raw.startswith("pending:"):
                detail.test_state = "pending"
                return
            result = ConnectionResult.model_validate_json(raw)
            if result.success:
                now = datetime.now(UTC)
                expiry = result.expires_at
                if (
                    expiry is None
                    or not result.tested_at <= now < expiry
                    or (expiry - result.tested_at).total_seconds() != LIFETIME
                ):
                    return
            detail.last_test = result
            detail.test_state = "success" if result.success else "failed"
        except (
            RedisError,
            TimeoutError,
            OSError,
            ValidationError,
            ValueError,
            TypeError,
            AttributeError,
        ):
            return
