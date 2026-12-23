"""Verify the event at the API/publisher boundary with real Redis, JWT and MySQL."""

from io import StringIO

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_account_writes import CHANGE, CHANGE_BODY, CREATE, authenticate, created, registration
from test_sessions import CURRENT, LOGIN, PASSWORD, SESSION, USER_ID, browser, check, form, update
from test_sessions import env as env
from test_sessions import keys as keys
from test_sessions import migrated as migrated
from test_sessions import migration_dir as migration_dir

from app import main
from app.core.logging import logger
from app.modules.admin_users import repository
from app.modules.operation_logs.publisher import Publisher

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]


@pytest.fixture
def messages(monkeypatch):
    captured = []
    monkeypatch.setattr(
        Publisher, "submit", lambda self, item: captured.append(item.model_dump(mode="json"))
    )
    return captured


@pytest.fixture(autouse=True)
def log_output(monkeypatch):
    stream = StringIO()
    configure = main.configure_logging

    def capture(settings):
        configure(settings)
        logger.handlers[0].setStream(stream)

    monkeypatch.setattr(main, "configure_logging", capture)
    return stream


async def test_exact_successes(env, messages, capsys, log_output):
    c = env.c
    c.headers["X-Forwarded-For"] = "192.0.2.99"
    assert (await c.post(LOGIN, json=await form(c, password="wrong"))).status_code == 401
    assert not messages
    signed = await c.post(LOGIN, json=await form(c))
    check(signed, 200)
    c.headers["X-CSRF-Token"] = signed.json()["data"]["csrf_token"]
    token = c.cookies[SESSION]
    check(await c.get(CURRENT), 200)
    check(await c.get(CREATE), 200)
    check(await c.get(CREATE + "/" + USER_ID), 200)
    assert (await c.get("/api/v1/health/live")).status_code == 200
    try:
        result = await c.post(CREATE, json=await registration(c))
        new = created(result)
        duplicate = await c.post(CREATE, json=await registration(c))
        assert duplicate.status_code == 409
        changed = await c.patch(CHANGE, json=CHANGE_BODY)
        check(changed, 204)
        check(await c.delete(CURRENT, headers={"Cookie": SESSION + "=" + token}), 204)
        assert [x["action"] for x in messages] == [
            "auth.login",
            "admin_users.create",
            "admin_users.create",
            "admin_users.change_own_password",
        ]
        for item, response in zip(messages, [signed, result, duplicate, changed], strict=True):
            assert item["request_id"] == response.headers["X-Request-ID"]
            assert item["operator_id"] == int(USER_ID)
            assert item["operator_name"] == "测试人员"
            assert item["ip_address"] == "198.51.100.17" and item["success"] is (
                response is not duplicate
            )
        assert len({x["event_id"] for x in messages}) == 4
        assert [x["details"] for x in messages] == [
            None,
            {"id": new["id"], "username": "user_1", "real_name": "示例"},
            {"error_code": "USERNAME_CONFLICT", "error_message": "账号资料已被使用"},
            None,
        ]
        output = capsys.readouterr()
        assert result.headers["x-request-id"] in log_output.getvalue()
        for value in (
            new["initial_password"],
            PASSWORD,
            CHANGE_BODY["new_password"],
            token,
            "$argon2",
            c.headers["X-CSRF-Token"],
        ):
            assert value not in str(messages) + output.out + output.err + log_output.getvalue()
    finally:
        await update(env, "UPDATE admin_users SET created_by=NULL")


async def test_explicit_logout_only(env, messages, monkeypatch):
    c = env.c
    check(await c.delete(CURRENT), 204)
    await authenticate(c)
    assert (await c.delete(CURRENT, headers={"X-CSRF-Token": "wrong"})).status_code == 403
    result = await c.delete(CURRENT)
    check(result, 204)
    check(await c.delete(CURRENT), 204)
    assert [x["action"] for x in messages] == ["auth.login", "auth.logout"]
    assert messages[-1]["request_id"] == result.headers["X-Request-ID"]
    await authenticate(c)
    env.clock[0] += 28800
    check(await c.delete(CURRENT), 204)
    env.clock[0] -= 28800
    await authenticate(c)
    await update(env, "UPDATE admin_users SET status=0")
    check(await c.delete(CURRENT), 204)
    await update(env, "UPDATE admin_users SET status=1")
    await authenticate(c)

    calls = []

    async def fault(session, user_id):
        calls.append(user_id)
        raise TimeoutError("private-fault-canary")

    monkeypatch.setattr(repository, "get_by_id", fault)
    check(await c.delete(CURRENT), 204)
    assert calls == [int(USER_ID)]
    assert SESSION not in c.cookies
    assert [x["action"] for x in messages[2:]] == ["auth.login"] * 3


async def test_rollback_emits_failed_creation_and_password_change(env, messages):
    c = env.c
    await authenticate(c)

    def reject(session):
        session.flush()
        raise TimeoutError

    event.listen(Session, "before_commit", reject)
    try:
        create = await c.post(CREATE, json=await registration(c))
        change = await c.patch(CHANGE, json=CHANGE_BODY)
        assert create.status_code == change.status_code == 503
    finally:
        event.remove(Session, "before_commit", reject)
    assert [(x["action"], x["success"]) for x in messages] == [
        ("auth.login", True),
        ("admin_users.create", False),
        ("admin_users.change_own_password", False),
    ]
    for item, response in zip(messages[1:], (create, change), strict=True):
        assert item["request_id"] == response.headers["x-request-id"]
        assert item["details"] == {
            "error_code": "AUTH_DEPENDENCY_UNAVAILABLE",
            "error_message": "认证服务暂不可用",
        }
    async with env.engine.connect() as db:
        assert (await db.execute(text("SELECT password_version FROM admin_users"))).all() == [(7,)]


async def test_logging_failure_and_ambiguous_proxy(env, messages, monkeypatch, capsys, log_output):
    async with browser(env.options, ip="127.0.0.1") as c:
        c.headers["X-Forwarded-For"] = "192.0.2.1"
        await authenticate(c)
        assert messages[0]["ip_address"] is None

        def fail(*args):
            raise ValueError("private-fault-canary")

        monkeypatch.setattr(Publisher, "submit", fail)
        logout = await c.delete(CURRENT)
        check(logout, 204)
        await authenticate(c)
        try:
            created(await c.post(CREATE, json=await registration(c)))
            check(await c.patch(CHANGE, json=CHANGE_BODY), 204)
        finally:
            await update(env, "UPDATE admin_users SET created_by=NULL")
        output = capsys.readouterr()
        assert logout.headers["x-request-id"] in log_output.getvalue()
        assert "private-fault-canary" not in output.out + output.err + log_output.getvalue()
