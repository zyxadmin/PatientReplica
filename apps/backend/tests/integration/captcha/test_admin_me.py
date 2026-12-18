"""Current profile with two authenticated clients in disposable MySQL and Redis."""

from io import StringIO

import pytest
from sqlalchemy import text
from test_sessions import (
    CURRENT,
    LOGIN,
    PASSWORD,
    SESSION,
    USER_ID,
    browser,
    check,
    error,
    form,
    login,
    update,
)
from test_sessions import env as env
from test_sessions import keys as keys
from test_sessions import migrated as migrated
from test_sessions import migration_dir as migration_dir

from app.core.logging import logger

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
ME = "/api/v1/admin-users/me"


async def accounts(env):
    async with env.engine.connect() as db:
        return (await db.execute(text("SELECT * FROM admin_users ORDER BY id"))).all()


async def profile(client, **params):
    # Each application's lifespan binds its own log stream, including in fixture setup.
    stream = StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(logger.handlers[0], "stream", stream)
        result = await client.get(ME, params=params)
    check(result, 200)
    logs = stream.getvalue()
    assert result.headers["x-request-id"] in logs and "get_my_admin_profile" in logs
    for private in ("13900000001", "13800000042", "test@example.org", client.cookies[SESSION]):
        assert private not in logs
    assert "set-cookie" not in result.headers
    assert result.json()["code"] == "SUCCESS"
    return result.json()["data"]


async def test_only_the_signed_in_user(env, capsys):
    c = env.c
    raw, identity = await login(c)
    await update(
        env,
        """UPDATE admin_users SET created_at='2025-01-02 04:05:06',
        password_updated_at='2026-03-04 12:34:56.123456'""",
    )
    await update(
        env,
        """INSERT INTO admin_users
        (id, username, real_name, phone, email, password_hash,
         created_at, updated_at, password_updated_at)
        SELECT 42, 'second', '第二人', '13800000042', NULL, password_hash,
        '2024-06-02 08:00:00', '2025-02-03 08:00:00', '2025-01-01 09:30:00'
        FROM admin_users WHERE username='tester'""",
    )
    before = await accounts(env)
    assert len(before) == 2
    first = await profile(c)
    assert first == dict(
        id=USER_ID,
        username="tester",
        real_name="测试人员",
        phone="13900000001",
        email="test@example.org",
        status=1,
        created_at="2025-01-02T04:05:06Z",
        password_updated_at="2026-03-04T12:34:56.123456Z",
    )
    assert type(first["status"]) is int
    assert await profile(c, id="42", user_id="42") == first
    async with browser(env.options) as other:
        signed = await other.post(
            LOGIN, json=await form(other, username="second", password=PASSWORD)
        )
        check(signed, 200)
        assert signed.json()["data"]["id"] == "42"
        second = await profile(other)
        assert second == dict(
            id="42",
            username="second",
            real_name="第二人",
            phone="13800000042",
            email=None,
            status=1,
            created_at="2024-06-02T08:00:00Z",
            password_updated_at="2025-01-01T09:30:00Z",
        )
    assert await profile(c) == first
    assert (await c.get(CURRENT)).json()["data"] == identity
    assert await accounts(env) == before
    output = capsys.readouterr()
    for value in (raw, identity["csrf_token"], first["phone"], second["phone"], first["email"]):
        assert value not in output.out + output.err


async def test_reject_invalid_identity(env):
    c = env.c
    error(await c.get(ME), 401, "AUTH_UNAUTHORIZED")
    raw, _ = await login(c)
    error(await c.get(ME, headers={"Cookie": SESSION + "=invalid"}), 401, "AUTH_UNAUTHORIZED")
    headers = {"Cookie": SESSION + "=" + raw}
    for sql in ("status=0", "status=1,password_version=8"):
        await update(env, f"UPDATE admin_users SET {sql}")
        error(await c.get(ME, headers=headers), 401, "AUTH_UNAUTHORIZED")
    await update(env, "UPDATE admin_users SET password_version=7")
    env.clock[0] += 28800
    error(await c.get(ME, headers=headers), 401, "AUTH_UNAUTHORIZED")
    env.clock[0] -= 28800
    await update(env, "DELETE FROM admin_users")
    error(await c.get(ME, headers=headers), 401, "AUTH_UNAUTHORIZED")


async def test_redis_outage_does_not_block_profile(env, instance):
    await login(env.c)
    instance.stop()
    try:
        assert (await profile(env.c))["id"] == USER_ID
    finally:
        instance.restart()


async def test_mysql_outage_does_not_return_stale_data(env, migrated):
    await login(env.c)
    migrated.stop()
    try:
        error(await env.c.get(ME), 503, "AUTH_DEPENDENCY_UNAVAILABLE")
    finally:
        migrated.start()
