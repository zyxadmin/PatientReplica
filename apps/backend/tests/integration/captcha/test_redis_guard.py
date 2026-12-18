import asyncio
from uuid import UUID

import pytest

from app.integrations.redis_guard import RedisGuard

pytestmark = pytest.mark.asyncio


async def test_redis_fixture_is_local_disposable_and_empty(redis_db, instance, config):
    assert await redis_db.dbsize() == 0
    assert instance.url not in repr(config)
    assert await redis_db.set("probe", b"ok", ex=10)
    assert await redis_db.get("probe") == b"ok"


async def test_binding_purpose_refresh_and_one_attempt(redis_db, config):
    guard = RedisGuard(redis_db, config)
    binding = "synthetic-browser-id-not-for-storage"
    old = await guard.issue("login", binding, "Q7Z3A")
    fresh = await guard.issue("login", binding, "H9F3E")
    registration = await guard.issue("register", binding, "X2P3R")
    assert len({UUID(token) for token in (old, fresh, registration)}) == 3
    keys = await redis_db.keys("*")
    assert len(keys) == 2
    for key in keys:
        assert key.startswith(b"pr:test:admin:captcha:")
        assert binding.encode() not in key
        assert 115 <= await redis_db.ttl(key) <= 120
        raw = await redis_db.dump(key)
        assert all(code not in raw.upper() for code in (b"Q7Z3A", b"H9F3E", b"X2P3R"))
    assert not await guard.consume("login", binding, old, "Q7Z3A")
    assert not await guard.consume("login", binding, registration, "X2P3R")
    assert not await guard.consume("register", binding, fresh, "H9F3E")
    assert not await guard.consume("login", "other", fresh, "H9F3E")
    assert await guard.consume("login", binding, fresh, "h9f3e")
    assert not await guard.consume("login", binding, fresh, "H9F3E")
    assert not await guard.consume("register", "other", registration, "X2P3R")
    assert await guard.consume("register", binding, registration, "x2p3r")
    assert not await guard.consume("register", binding, registration, "X2P3R")
    assert await redis_db.dbsize() == 0


@pytest.mark.parametrize("purpose", ["login", "register"])
async def test_wrong_answer_spends_the_challenge(redis_db, config, purpose):
    guard = RedisGuard(redis_db, config)
    token = await guard.issue(purpose, "owner", "Q7Z3A")
    assert not await guard.consume(purpose, "owner", token, "Q7Z3B")
    assert not await guard.consume(purpose, "owner", token, "Q7Z3A")
    assert await redis_db.dbsize() == 0


async def test_allowed_request_does_not_slide_window(redis_db, config):
    guard = RedisGuard(redis_db, config)
    assert await guard.hit("login", "one", 3, 60) == 0
    [key] = await redis_db.keys("*")
    assert 55000 <= await redis_db.pttl(key) <= 60000
    assert await redis_db.pexpire(key, 5000)
    before = await redis_db.pttl(key)
    assert await guard.hit("login", "one", 3, 60) == 0
    assert 0 < await redis_db.pttl(key) <= before


async def test_concurrent_consume_has_exactly_one_winner(redis_db, config):
    guard = RedisGuard(redis_db, config)
    challenge = await guard.issue("login", "browser", "H7K6P")
    results = await asyncio.gather(
        *(guard.consume("login", "browser", challenge, "H7K6P") for _ in range(16))
    )
    assert results.count(True) == 1 and results.count(False) == 15
    assert await redis_db.dbsize() == 0


async def test_real_expiration_and_key_separation(redis_db, config):
    guard = RedisGuard(redis_db, config)
    challenge = await guard.issue("login", "reader", "X2P3R")
    [key] = await redis_db.keys("*")
    assert 115000 <= await redis_db.pttl(key) <= 120000
    # Only shorten the lifetime after proving the production default on real Redis.
    assert await redis_db.pexpire(key, 100)
    await asyncio.sleep(0.2)
    assert not await guard.consume("login", "reader", challenge, "X2P3R")


async def test_answer_digest_bound_to_secret(redis_db, config, monkeypatch):
    from app.core.config import Settings

    token = await RedisGuard(redis_db, config).issue("login", "reader", "X2P3R")
    monkeypatch.setenv("CAPTCHA_SECRET", "a" * 64)
    other = RedisGuard(redis_db, Settings(_env_file=None))
    assert not await other.consume("login", "reader", token, "X2P3R")


async def test_fixed_window_is_atomic_private_and_does_not_slide(redis_db, config):
    guard = RedisGuard(redis_db, config)
    subject = "fictional-account-and-source"

    async def attempt():
        return await guard.hit("login", subject, 5, 60)

    times = await asyncio.gather(*(attempt() for _ in range(24)))
    assert times.count(0) == 5
    assert sum(1 <= remaining <= 60 for remaining in times) == 19
    [key] = await redis_db.keys("*")
    assert key.startswith(b"pr:test:admin:rate:")
    assert subject.encode() not in key
    assert 55000 <= await redis_db.pttl(key) <= 60000
    assert await redis_db.pexpire(key, 2500)
    assert 1 <= await attempt() <= 3
    assert 0 < await redis_db.pttl(key) <= 2500
    assert await guard.hit("login", "another", 5, 60) == 0
    assert await guard.hit("register", subject, 5, 60) == 0
    assert await redis_db.pexpire(key, 100)
    await asyncio.sleep(0.2)
    assert await attempt() == 0
    assert 55000 <= await redis_db.pttl(key) <= 60000
