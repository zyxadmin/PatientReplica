"""Authenticated writes on a fresh migrated database. Reuse the frozen login fixtures."""

import asyncio
import base64
import string
import threading
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from argon2 import PasswordHasher
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_sessions import (
    CODE,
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

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
IMAGE = "/api/v1/registration-captchas"
CREATE = "/api/v1/admin-users"
CHANGE = CREATE + "/me/password"
NEW = "Lower123"
CHANGE_BODY = {"current_password": PASSWORD, "new_password": NEW}


async def rows(ctx):
    async with ctx.engine.connect() as db:
        result = await db.execute(text("SELECT * FROM admin_users ORDER BY id"))
        return [dict(row) for row in result.mappings()]


async def authenticate(client):
    raw, data = await login(client)
    client.headers["X-CSRF-Token"] = data["csrf_token"]
    return raw


@pytest_asyncio.fixture
async def account(env):
    env.raw = await authenticate(env.c)
    try:
        yield env
    finally:
        # The next seed deletes all rows. Break only this fixture's self-reference.
        await update(env, "UPDATE admin_users SET created_by=NULL WHERE created_by IS NOT NULL")


def details(index=1):
    return dict(
        username=f" User_{index} ",
        real_name=" 示例 ",
        phone=f" 138{index:08d} ",
        captcha_id=str(uuid4()),
        captcha_code=CODE.lower(),
    )


async def registration(client, index=1):
    response = await client.post(IMAGE)
    check(response, 201)
    assert "set-cookie" not in response.headers
    data = response.json()["data"]
    assert set(data) == {"captcha_id", "image_base64", "expires_in"}
    assert data["expires_in"] == 120 and UUID(data["captcha_id"])
    assert base64.b64decode(data["image_base64"], validate=True).startswith(b"\x89PNG")
    return details(index) | {"captcha_id": data["captcha_id"]}


def created(response):
    check(response, 201)
    assert "set-cookie" not in response.headers
    data = response.json()["data"]
    assert response.json()["code"] == "SUCCESS"
    assert set(data) == {"id", "username", "initial_password"}
    assert isinstance(data["id"], str) and data["id"].isdigit()
    secret = data["initial_password"]
    assert len(secret) == 20
    for group in (
        string.ascii_lowercase,
        string.ascii_uppercase,
        string.digits,
        string.punctuation,
    ):
        assert set(secret).intersection(group)
    return data


async def signin(client, username, password):
    return await client.post(LOGIN, json=await form(client, username=username, password=password))


async def verify_denial_then_promote(account, client, child_id):
    before = await rows(account)
    assert not next(row for row in before if row["id"] == int(child_id))["is_admin"]
    images = set(await account.redis.keys("*:captcha:register:*"))
    error(await client.post(IMAGE), 403, "AUTH_FORBIDDEN")
    error(await client.post(CREATE, json=details()), 403, "AUTH_FORBIDDEN")
    assert await rows(account) == before
    assert set(await account.redis.keys("*:captcha:register:*")) == images
    async with account.engine.begin() as db:
        await db.execute(
            text("UPDATE admin_users SET is_admin=1 WHERE id=:id"), {"id": int(child_id)}
        )


async def test_creator_child_and_lost_response(account, capsys):
    a = account.c
    request = await registration(a)
    data = created(await a.post(CREATE, json=request))
    assert data["username"] == "user_1"
    initial = data["initial_password"]
    creator, child = await rows(account)
    assert creator["id"] == int(USER_ID) and str(child["id"]) == data["id"]
    assert child["created_by"] == creator["id"]
    assert child["username"] == "user_1" and child["real_name"] == "示例"
    assert child["phone"] == "13800000001" and child["email"] is None
    assert child["status"] == child["password_version"] == 1 and not child["must_change_password"]
    assert child["password_hash"].startswith("$argon2id$")
    assert PasswordHasher().verify(child["password_hash"], initial)
    assert initial not in str(child) and a.cookies[SESSION] == account.raw
    current = await a.get(CURRENT)
    assert current.json()["data"]["id"] == USER_ID
    replay = await a.post(CREATE, json=request)
    error(replay, 400, "CAPTCHA_INVALID")
    retry = await a.post(CREATE, json=await registration(a))
    assert retry.status_code == 409 and retry.json()["data"] is None
    assert await rows(account) == [creator, child]
    async with browser(account.options) as b:
        signed = await signin(b, "USER_1", initial)
        check(signed, 200)
        assert signed.json()["data"]["id"] == data["id"]
        profile = await b.get(CURRENT)
        assert set(profile.json()["data"]) == {
            "id",
            "username",
            "real_name",
            "csrf_token",
            "expires_at",
        }
        b.headers["X-CSRF-Token"] = profile.json()["data"]["csrf_token"]
        await verify_denial_then_promote(account, b, child["id"])
        grand = created(await b.post(CREATE, json=await registration(b, 2) | {"email": " "}))
        assert grand["initial_password"] != initial
        assert (await rows(account))[-1]["created_by"] == child["id"]
        bad = await b.patch(CHANGE, json={"current_password": initial, "new_password": initial})
        error(bad, 400, "PASSWORD_UNCHANGED")
        done = await b.patch(CHANGE, json={"current_password": initial, "new_password": NEW})
        check(done, 204)
        assert SESSION not in b.cookies
        error(await signin(b, "user_1", initial), 401, "AUTH_INVALID_CREDENTIALS")
        check(await signin(b, "user_1", NEW), 200)
    assert (await a.get(CURRENT)).json()["data"]["id"] == USER_ID
    assert (await rows(account))[0] == creator
    logs = capsys.readouterr()
    output = (
        logs.out + logs.err + current.text + signed.text + profile.text + retry.text + replay.text
    )
    for secret in (
        initial,
        NEW,
        account.raw,
        child["password_hash"],
        "13800000001",
        "initial_password",
    ):
        assert secret not in output


async def protected_requests(c, status, code, headers=None):
    for method, path, body in (
        ("POST", IMAGE, None),
        ("POST", CREATE, details()),
        ("PATCH", CHANGE, CHANGE_BODY),
    ):
        result = await c.request(method, path, headers=headers, json=body)
        error(result, status, code)
        assert "set-cookie" not in result.headers


async def test_protection_precedes_writes(account):
    a = account.c
    before = await rows(account)
    async with browser(account.options) as b:
        await protected_requests(b, 401, "AUTH_UNAUTHORIZED")
        await authenticate(b)
        await protected_requests(a, 403, "AUTH_ORIGIN_FORBIDDEN", {"Origin": "https://bad.test"})
        await protected_requests(
            a, 403, "AUTH_CSRF_INVALID", {"X-CSRF-Token": b.headers["X-CSRF-Token"]}
        )
        del b.headers["X-CSRF-Token"]
        await protected_requests(b, 403, "AUTH_CSRF_INVALID")
    assert (await rows(account)) == before
    assert not await account.redis.keys("*:captcha:register:*")
    for field, value in (("status", 0), ("password_version", 8)):
        await update(account, f"UPDATE admin_users SET {field}={value}")
        snapshot = await rows(account)
        await protected_requests(a, 401, "AUTH_UNAUTHORIZED")
        assert await rows(account) == snapshot
        await update(account, "UPDATE admin_users SET status=1,password_version=7")
    account.clock[0] += 28800
    await protected_requests(a, 401, "AUTH_UNAUTHORIZED")
    assert not await account.redis.keys("*:captcha:register:*")
    assert len(await rows(account)) == 1


async def test_field_boundaries_and_injected_fields(account):
    c = account.c
    valid = await registration(c)
    before = await rows(account)
    for key in valid:
        error(
            await c.post(CREATE, json={k: v for k, v in valid.items() if k != key}),
            422,
            "COMMON_VALIDATION_ERROR",
        )
    for patch in (
        {"username": "abc"},
        {"username": "user@name"},
        {"real_name": "  "},
        {"phone": 13800000001},
        {"phone": "12800000001"},
        {"email": "not-an-address"},
        {"email": False},
        {"status": 1},
        {"password": "Injected123!"},
        {"created_by": USER_ID},
        {"password_version": 99},
        {"id": "1"},
        {"captcha_id": "invalid"},
        {"captcha_code": "１２３４５"},
    ):
        result = await c.post(CREATE, json=valid | patch)
        error(result, 422, "COMMON_VALIDATION_ERROR")
        assert "Injected123!" not in result.text
    assert await rows(account) == before
    created(await c.post(CREATE, json=valid | {"email": " Example+tag@Example.ORG "}))
    assert (await rows(account))[1]["email"] == "example+tag@example.org"
    created(await c.post(CREATE, json=await registration(c, 2) | {"email": None}))
    assert (await rows(account))[2]["email"] is None


async def test_use_once_jti_purpose_refresh_and_expiry(account):
    c = account.c
    old = await registration(c)
    valid = await registration(c)
    assert old["captcha_id"] != valid["captcha_id"]
    [key] = await account.redis.keys("*:captcha:register:*")
    assert 110 <= await account.redis.ttl(key) <= 120
    assert CODE.encode() not in await account.redis.get(key)
    async with browser(account.options) as b:
        await authenticate(b)
        error(await b.post(CREATE, json=valid), 400, "CAPTCHA_INVALID")
    image = await form(c)
    error(
        await c.post(CREATE, json=valid | {"captcha_id": image["captcha_id"]}),
        400,
        "CAPTCHA_INVALID",
    )
    error(
        await c.post(LOGIN, json=image | {"captcha_id": valid["captcha_id"]}),
        400,
        "CAPTCHA_INVALID",
    )
    error(await c.post(CREATE, json=old), 400, "CAPTCHA_INVALID")
    created(await c.post(CREATE, json=valid))
    valid = await registration(c, 2)
    error(await c.post(CREATE, json=valid | {"captcha_code": "K8K5M"}), 400, "CAPTCHA_INVALID")
    error(await c.post(CREATE, json=valid), 400, "CAPTCHA_INVALID")
    expiring = await registration(c, 2)
    assert await account.redis.pexpire(key, 1)
    await asyncio.sleep(0.03)
    error(await c.post(CREATE, json=expiring), 400, "CAPTCHA_INVALID")
    assert len(await rows(account)) == 2
    single = await registration(c, 2)
    results = await asyncio.gather(*(c.post(CREATE, json=single) for _ in range(2)))
    assert sorted(r.status_code for r in results) == [201, 400]
    assert len(await rows(account)) == 3


@pytest.mark.parametrize(
    ("field", "left", "right", "code"),
    [
        ("username", " Shared_1 ", "SHARED_1", "USERNAME_CONFLICT"),
        ("phone", "13900000099", " 13900000099 ", "PHONE_CONFLICT"),
        ("email", " User@Example.org ", "user@example.ORG", "EMAIL_CONFLICT"),
    ],
)
async def test_concurrent_conflict_preserves_winner(account, field, left, right, code):
    async with browser(account.options) as b:
        await authenticate(b)
        clients = [account.c, b]
        bodies = [
            await registration(clients[0], 1) | {field: left},
            await registration(b, 2) | {field: right},
        ]
        results = await asyncio.gather(
            *(c.post(CREATE, json=d) for c, d in zip(clients, bodies, strict=True))
        )
        assert sorted(r.status_code for r in results) == [201, 409]
        winner = next(i for i, r in enumerate(results) if r.status_code == 201)
        data = created(results[winner])
        error(results[1 - winner], 409, code)
        assert "initial_password" not in results[1 - winner].text
        error(
            await clients[1 - winner].post(CREATE, json=bodies[1 - winner]), 400, "CAPTCHA_INVALID"
        )
        _, child = await rows(account)
        assert str(child["id"]) == data["id"]
        assert child["username"] == bodies[winner]["username"].strip().lower()
        assert child["phone"] == bodies[winner]["phone"].strip()
        assert PasswordHasher().verify(child["password_hash"], data["initial_password"])


async def test_password_rules_and_all_devices(account, capsys):
    c = account.c
    before = await rows(account)
    for patch in (
        {"new_password": "Aa!1abc"},
        {"new_password": "abcdefgh1"},
        {"new_password": "aA123456\n"},
        {"new_password": "Ab1" * 43},
        {"current_password": None},
        {"user_id": USER_ID},
        {"password_version": 7},
    ):
        response = await c.patch(CHANGE, json=CHANGE_BODY | patch)
        error(response, 422, "COMMON_VALIDATION_ERROR")
        assert NEW not in response.text
    bad = await c.patch(CHANGE, json=CHANGE_BODY | {"current_password": "abc"})
    error(bad, 403, "CURRENT_PASSWORD_INVALID")
    assert c.cookies[SESSION] == account.raw and await rows(account) == before
    async with browser(account.options) as b:
        other = await authenticate(b)
        response = await c.patch(CHANGE, json=CHANGE_BODY)
        check(response, 204)
        assert SESSION not in c.cookies and "max-age=0" in response.headers["set-cookie"].lower()
        [changed] = await rows(account)
        assert changed["password_version"] == 8
        assert changed["updated_at"] > before[0]["updated_at"]
        assert changed["password_updated_at"] > before[0]["password_updated_at"]
        assert PasswordHasher().verify(changed["password_hash"], NEW)
        for old in (other, account.raw):
            error(
                await c.get(CURRENT, headers={"Cookie": SESSION + "=" + old}),
                401,
                "AUTH_UNAUTHORIZED",
            )
        await protected_requests(b, 401, "AUTH_UNAUTHORIZED")
        error(await signin(c, "tester", PASSWORD), 401, "AUTH_INVALID_CREDENTIALS")
        check(await signin(c, "tester", NEW), 200)
        check(await c.get(CURRENT), 200)
    logs = capsys.readouterr()
    for value in (PASSWORD, NEW, changed["password_hash"], account.raw):
        assert value not in logs.out + logs.err


async def test_concurrent_change_one_winner(account, monkeypatch):
    c = account.c
    gate = threading.Barrier(2, timeout=8)
    original = PasswordHasher.verify

    def wait(self, encoded, password):
        result = original(self, encoded, password)
        if password == PASSWORD:
            gate.wait()
        return result

    monkeypatch.setattr(PasswordHasher, "verify", wait)
    choices = [NEW, "Another8"]
    results = await asyncio.gather(
        *(c.patch(CHANGE, json=CHANGE_BODY | {"new_password": p}) for p in choices)
    )
    assert sorted(r.status_code for r in results) == [204, 409]
    i = next(i for i, r in enumerate(results) if r.status_code == 204)
    error(results[1 - i], 409, "ACCOUNT_CHANGED")
    [user] = await rows(account)
    assert user["password_version"] == 8
    assert original(PasswordHasher(), user["password_hash"], choices[i])


async def test_creator_changed_during_registration(account, monkeypatch):
    c = account.c
    valid = await registration(c)
    started, release = threading.Event(), threading.Event()
    original = PasswordHasher.hash

    def delay(self, password, *args, **kwargs):
        if password != NEW:
            started.set()
            assert release.wait(12)
        return original(self, password, *args, **kwargs)

    monkeypatch.setattr(PasswordHasher, "hash", delay)
    task = asyncio.create_task(c.post(CREATE, json=valid))
    try:
        assert await asyncio.to_thread(started.wait, 4)
        check(await c.patch(CHANGE, json=CHANGE_BODY), 204)
    finally:
        release.set()
        result = await task
    error(result, 409, "ACCOUNT_CHANGED")
    [user] = await rows(account)
    assert user["password_version"] == 8
    assert not await account.redis.keys("*:captcha:register:*")


@pytest.mark.parametrize("operation", ["create", "change"])
async def test_disabled_during_hash_cannot_commit(account, monkeypatch, operation):
    c = account.c
    method, path, data = (
        ("POST", CREATE, await registration(c))
        if operation == "create"
        else ("PATCH", CHANGE, CHANGE_BODY)
    )
    entered, release = threading.Event(), threading.Event()
    original = PasswordHasher.hash

    def delayed(self, password, *args, **kwargs):
        entered.set()
        assert release.wait(12)
        return original(self, password, *args, **kwargs)

    monkeypatch.setattr(PasswordHasher, "hash", delayed)
    task = asyncio.create_task(c.request(method, path, json=data))
    try:
        if await asyncio.to_thread(entered.wait, 4):
            await update(account, "UPDATE admin_users SET status=0")
            snapshot = await rows(account)
    finally:
        release.set()
        response = await task
    assert entered.is_set(), response.status_code
    error(response, 409, "ACCOUNT_CHANGED")
    assert snapshot[0]["password_version"] == 7 and snapshot[0]["status"] == 0
    assert await rows(account) == snapshot and c.cookies[SESSION] == account.raw


async def test_write_timeout_rolls_back_and_spends_captcha(account):
    c = account.c
    initial = await rows(account)
    data = await registration(c)
    flushed = []

    def timeout(session):
        session.flush()
        row = session.execute(text("SELECT COUNT(*),MAX(password_version) FROM admin_users")).one()
        flushed.append(tuple(row))
        raise TimeoutError("test-only write timeout")

    event.listen(Session, "before_commit", timeout)
    try:
        for method, path, body in (("POST", CREATE, data), ("PATCH", CHANGE, CHANGE_BODY)):
            result = await c.request(method, path, json=body)
            error(result, 503, "AUTH_DEPENDENCY_UNAVAILABLE")
            assert "initial_password" not in result.text
            assert await rows(account) == initial and c.cookies[SESSION] == account.raw
    finally:
        event.remove(Session, "before_commit", timeout)
    assert flushed == [(2, 7), (1, 8)]
    error(await c.post(CREATE, json=data), 400, "CAPTCHA_INVALID")
    check(await c.get(CURRENT), 200)


async def test_account_limits_across_devices(account):
    c = account.c
    child = created(await c.post(CREATE, json=await registration(c)))
    before = await rows(account)
    async with browser(account.options, ip="198.51.100.43") as b:
        await authenticate(b)
        for _ in range(9):
            await registration(c)
            error(await c.post(CREATE, json=details()), 400, "CAPTCHA_INVALID")
        for _ in range(5):
            bad = await c.patch(CHANGE, json=CHANGE_BODY | {"current_password": "bad"})
            error(bad, 403, "CURRENT_PASSWORD_INVALID")
        for method, path, body, window in (
            ("POST", IMAGE, None, 60),
            ("POST", CREATE, details(), 60),
            ("PATCH", CHANGE, CHANGE_BODY, 900),
        ):
            result = await b.request(method, path, json=body)
            error(result, 429, "COMMON_RATE_LIMITED")
            assert window - 25 <= int(result.headers["retry-after"]) <= window
    assert await rows(account) == before
    async with browser(account.options) as same_ip:
        signed = await signin(same_ip, child["username"], child["initial_password"])
        check(signed, 200)
        same_ip.headers["X-CSRF-Token"] = signed.json()["data"]["csrf_token"]
        await verify_denial_then_promote(account, same_ip, child["id"])
        created(await same_ip.post(CREATE, json=await registration(same_ip, 2)))
        check(
            await same_ip.patch(
                CHANGE, json=CHANGE_BODY | {"current_password": child["initial_password"]}
            ),
            204,
        )
    assert (await rows(account))[0] == before[0]


async def test_redis_outage_has_no_write_side_effects(account, instance):
    c = account.c
    valid = await registration(c)
    before = await rows(account)
    instance.stop()
    try:
        for method, path, body in (
            ("POST", IMAGE, None),
            ("POST", CREATE, valid),
            ("PATCH", CHANGE, CHANGE_BODY),
        ):
            response = await c.request(method, path, json=body)
            error(response, 503, "AUTH_DEPENDENCY_UNAVAILABLE")
        check(await c.get(CURRENT), 200)
    finally:
        instance.restart()
    assert await rows(account) == before
    error(await c.post(CREATE, json=valid), 400, "CAPTCHA_INVALID")
