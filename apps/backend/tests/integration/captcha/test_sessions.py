"""Real isolated MySQL + Redis and independent RS256 test vectors. No application secrets."""

import asyncio
import base64
import json
import secrets
import shutil
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from argon2 import PasswordHasher
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import text

from app.core.config import Settings
from app.db.mysql import create_engine
from app.main import create_app
from app.modules.auth import captcha, tokens

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
ORIGIN = "https://admin.example.test"
LOGIN = "/api/v1/sessions"
CURRENT = LOGIN + "/current"
IMAGE = "/api/v1/login-captchas"
SESSION = "__Host-pr_session"
BINDING = "__Host-pr_login_binding"
NOW = 1_850_000_000
USER_ID = "9007199254740995"
# A legacy password must be checked verbatim even if it fails the new password rules.
PASSWORD = " abc "
CODE = "Q7Z3A"
BAD = "incorrect-only-test"
BACKEND = Path(__file__).resolve().parents[3]


def encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def sign(key, claims, **changes):
    header = {"alg": "RS256", "typ": "JWT", "kid": "active", **changes}
    message = ".".join(encode(json.dumps(x).encode()) for x in (header, claims))
    digest = hashes.SHA512() if header["alg"] == "RS512" else hashes.SHA256()
    signature = key.sign(message.encode(), padding.PKCS1v15(), digest)
    return message + "." + encode(signature)


def inspect_token(raw, key):
    head, body, signature = raw.split(".")
    key.public_key().verify(
        decode(signature), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    assert json.loads(decode(head)) == {"alg": "RS256", "kid": "active", "typ": "JWT"}
    claims = json.loads(decode(body))
    assert set(claims) == {"iss", "aud", "sub", "iat", "exp", "jti", "pwd_ver"}
    assert claims["iss"] == "test-issuer" and claims["aud"] == "admin-api"
    assert claims["sub"] == USER_ID and claims["pwd_ver"] == 7
    assert claims["iat"] == NOW and claims["exp"] == NOW + 28800
    assert len(decode(claims["jti"])) == 32
    return claims


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    root = tmp_path_factory.mktemp("session-keys")
    private = {}
    public = {}
    for label in ("active", "previous", "untrusted"):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private[label] = key
        path = root / f"{label}.pub"
        path.write_bytes(
            key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )
        public[label] = path
    signing = root / "signing.pem"
    signing.write_bytes(
        private["active"].private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return SimpleNamespace(signing=signing, private=private, public=public)


@pytest.fixture(scope="module")
def migration_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("session-migration")


@pytest.fixture
def migrated(mysql, migration_dir):
    # Run before adding any Redis or JWT settings to the test process.
    if not (migration_dir / "done").exists():
        shutil.copy(BACKEND / "alembic.ini", migration_dir)
        for folder in ("app", "migrations"):
            shutil.copytree(
                BACKEND / folder,
                migration_dir / folder,
                ignore=shutil.ignore_patterns("__pycache__"),
                dirs_exist_ok=True,
            )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=migration_dir,
            check=True,
            timeout=45,
        )
        (migration_dir / "done").touch()
    return mysql


@asynccontextmanager
async def browser(options, ip="198.51.100.17"):
    app = create_app(Settings(_env_file=None, **options))
    transport = httpx.ASGITransport(app=app, client=(ip, 1234))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN}) as c,
    ):
        yield c


@pytest_asyncio.fixture
async def env(migrated, instance, redis_db, keys, monkeypatch):
    now = [NOW]
    monkeypatch.setattr(tokens, "now_epoch", lambda: now[0])
    monkeypatch.setattr(captcha, "generate_code", lambda: CODE)
    options = migrated.settings.model_dump() | dict(
        redis_url=instance.url,
        trusted_origins=(ORIGIN, "https://other.example.test"),
        captcha_secret=secrets.token_hex(32),
        rate_limit_secret=secrets.token_hex(32),
        jwt_active_kid="active",
        jwt_private_key_path=keys.signing,
        jwt_public_keys={k: keys.public[k] for k in ("active", "previous")},
        jwt_issuer="test-issuer",
        jwt_audience="admin-api",
        csrf_secret=secrets.token_hex(32),
    )
    engine = create_engine(migrated.settings)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text("SELECT DATABASE()")) == migrated.settings.mysql_database
            await db.execute(text("DELETE FROM admin_users"))
            await db.execute(
                text("""
                INSERT INTO admin_users(id, username, real_name, phone, email,
                    password_hash, password_version, is_admin,
                    created_at, updated_at, password_updated_at)
                VALUES (:id, 'tester', '测试人员', '13900000001', 'test@example.org',
                    :password, 7, 1, UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6))
            """),
                {"id": int(USER_ID), "password": PasswordHasher().hash(PASSWORD)},
            )
        async with browser(options) as client:
            yield SimpleNamespace(
                c=client,
                engine=engine,
                redis=redis_db,
                clock=now,
                keys=keys.private,
                options=options,
            )
    finally:
        await engine.dispose()


async def update(env, sql):
    async with env.engine.begin() as db:
        await db.execute(text(sql))


async def form(client, **overrides):
    result = await client.post(IMAGE)
    assert result.status_code == 201 and BINDING in client.cookies
    return (
        dict(
            username=" TeStEr ",
            password=PASSWORD,
            captcha_id=result.json()["data"]["captcha_id"],
            captcha_code=CODE.lower(),
        )
        | overrides
    )


def check(response, status):
    assert response.status_code == status
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-request-id"]
    if status != 204:
        body = response.json()
        assert body["request_id"] == response.headers["x-request-id"]
        assert set(body) == {"request_id", "code", "message", "data"}
    else:
        assert response.content == b""


def error(response, status, code):
    check(response, status)
    assert response.json()["code"] == code and response.json()["data"] is None
    assert SESSION not in response.cookies
    return response.json()["message"]


def identity(response):
    check(response, 200)
    assert response.json()["code"] == "SUCCESS"
    data = response.json()["data"]
    assert set(data) == {"id", "username", "real_name", "expires_at", "csrf_token"}
    assert (data["id"], data["username"], data["real_name"]) == (USER_ID, "tester", "测试人员")
    assert data["expires_at"].endswith("Z")
    assert datetime.fromisoformat(data["expires_at"]) == datetime.fromtimestamp(NOW + 28800, UTC)
    assert isinstance(data["csrf_token"], str) and len(data["csrf_token"]) >= 32
    return data


async def login(c):
    response = await c.post(LOGIN, json=await form(c))
    data = identity(response)
    assert BINDING not in c.cookies
    [cookie] = [item for item in response.cookies.jar if item.name == SESSION]
    assert cookie.path == "/" and cookie.secure and not cookie.domain_specified
    [line] = [
        h.lower() for h in response.headers.get_list("set-cookie") if h.startswith(SESSION + "=")
    ]
    assert "httponly" in line and "samesite=lax" in line and "max-age=28800" in line
    assert cookie.value not in response.text
    return cookie.value, data


async def test_login_identity_logout_and_second_device(env, capsys):
    c = env.c
    error(await c.get(CURRENT), 401, "AUTH_UNAUTHORIZED")
    raw, data = await login(c)
    claims = inspect_token(raw, env.keys["active"])
    async with browser(env.options) as other:
        raw2, data2 = await login(other)
        assert inspect_token(raw2, env.keys["active"])["jti"] != claims["jti"]
        assert data2["csrf_token"] != data["csrf_token"]
        csrf = {"X-CSRF-Token": data["csrf_token"]}
        for headers in (
            {},
            {"X-CSRF-Token": data2["csrf_token"]},
            csrf | {"Origin": "https://bad.test"},
        ):
            expected = "AUTH_ORIGIN_FORBIDDEN" if "Origin" in headers else "AUTH_CSRF_INVALID"
            error(await c.delete(CURRENT, headers=headers), 403, expected)
            assert c.cookies[SESSION] == raw
        env.clock[0] += 28800 - 1
        response = await c.get(CURRENT)
        assert identity(response) == data and "set-cookie" not in response.headers
        result = await c.delete(CURRENT, headers=csrf)
        check(result, 204)
        assert SESSION not in c.cookies and "max-age=0" in result.headers["set-cookie"].lower()
        untrusted = {"Origin": "https://bad.test"}
        denied = await c.delete(CURRENT, headers=untrusted)
        error(denied, 403, "AUTH_ORIGIN_FORBIDDEN")
        assert "set-cookie" not in denied.headers
        repeated = await c.delete(CURRENT)
        check(repeated, 204)
        assert "max-age=0" in repeated.headers["set-cookie"].lower()
        error(
            await c.get(CURRENT, headers={"Authorization": "Bearer " + raw}),
            401,
            "AUTH_UNAUTHORIZED",
        )
        assert identity(await other.get(CURRENT)) == data2
        assert identity(await c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw})) == data
        env.clock[0] += 1
        denied = await other.delete(CURRENT, headers=untrusted)
        error(denied, 403, "AUTH_ORIGIN_FORBIDDEN")
        assert "set-cookie" not in denied.headers and other.cookies[SESSION] == raw2
        error(
            await c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw2}), 401, "AUTH_UNAUTHORIZED"
        )
        expired = await other.delete(CURRENT)
        check(expired, 204)
        assert "max-age=0" in expired.headers["set-cookie"].lower()
        assert SESSION not in other.cookies
    evidence = capsys.readouterr()
    for secret in (
        raw,
        raw2,
        claims["jti"],
        data["csrf_token"],
        PASSWORD,
        CODE,
        "tester",
        "13900000001",
    ):
        assert secret not in evidence.out + evidence.err
    for key in await env.redis.keys("*"):
        assert b":rate:" in key and await env.redis.ttl(key) > 0
        assert raw.encode() not in key and b"tester" not in key


async def test_cookie_verification_and_rotation(env):
    claims = dict(
        iss="test-issuer",
        aud="admin-api",
        sub=USER_ID,
        pwd_ver=7,
        iat=NOW,
        exp=NOW + 28800,
        jti=encode(secrets.token_bytes(32)),
    )
    active = env.keys["active"]

    async def fetch(c, raw):
        return await c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw})

    good = sign(active, claims)
    old = sign(env.keys["previous"], claims, kid="previous")
    assert identity(await fetch(env.c, good))
    assert identity(await fetch(env.c, old))
    options = env.options | {
        "jwt_public_keys": {"active": env.options["jwt_public_keys"]["active"]}
    }
    async with browser(options) as retired:
        error(await fetch(retired, old), 401, "AUTH_UNAUTHORIZED")
        assert identity(await fetch(retired, good))
    rs512 = sign(active, claims, alg="RS512")
    message, signature = rs512.rsplit(".", 1)
    active.public_key().verify(
        decode(signature), message.encode(), padding.PKCS1v15(), hashes.SHA512()
    )
    invalid = [
        "invalid",
        sign(env.keys["untrusted"], claims),
        sign(active, claims, kid="missing"),
        sign(active, claims, typ="wrong"),
        rs512,
        sign(active, claims | {"sub": "12345"}),
        sign(active, claims, jku="https://invalid.test/keys"),
        sign(active, claims, x5u="https://invalid.test/cert"),
        sign(active, claims, alg="none").rsplit(".", 1)[0] + ".",
    ]
    for field in claims:
        invalid.append(sign(active, {k: v for k, v in claims.items() if k != field}))
    for patch in (
        {"iss": "another"},
        {"aud": "another"},
        {"aud": ["admin-api"]},
        {"sub": int(USER_ID)},
        {"sub": "0" + USER_ID},
        {"sub": "9223372036854775808"},
        {"pwd_ver": "7"},
        {"pwd_ver": True},
        {"jti": 23},
        {"jti": ""},
        {"iat": str(NOW)},
        {"exp": str(NOW + 28800)},
        {"iat": NOW + 1, "exp": NOW + 28801},
        {"exp": NOW + 28801},
        {"iat": NOW - 28800, "exp": NOW},
    ):
        invalid.append(sign(active, claims | patch))
    for raw in invalid:
        error(await fetch(env.c, raw), 401, "AUTH_UNAUTHORIZED")


async def test_status_version_and_deleted_user(env):
    raw, data = await login(env.c)
    await update(env, "UPDATE admin_users SET status=0")
    error(await env.c.get(CURRENT), 401, "AUTH_UNAUTHORIZED")
    await update(env, "UPDATE admin_users SET status=1")
    assert identity(await env.c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw})) == data
    await update(env, "UPDATE admin_users SET password_version=8")
    error(
        await env.c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw}), 401, "AUTH_UNAUTHORIZED"
    )
    await update(env, "DELETE FROM admin_users")
    error(
        await env.c.get(CURRENT, headers={"Cookie": SESSION + "=" + raw}), 401, "AUTH_UNAUTHORIZED"
    )


async def test_input_and_source_rejected_before_consumption(env):
    c = env.c
    valid = await form(c)
    for name in valid:
        result = await c.post(LOGIN, json={k: v for k, v in valid.items() if k != name})
        error(result, 422, "COMMON_VALIDATION_ERROR")
    for change in (
        {"password": ""},
        {"password": "p" * 129},
        {"password": 123},
        {"username": "test@example.org"},
        {"username": "abc"},
        {"username": "a" * 31},
        {"username": None},
        {"captcha_code": "１２３４Ａ"},
        {"captcha_code": "A2B3"},
        {"captcha_id": "bad"},
        {"user_id": "2"},
        {"status": 1},
    ):
        result = await c.post(LOGIN, json=valid | change)
        error(result, 422, "COMMON_VALIDATION_ERROR")
        assert PASSWORD not in result.text and CODE.lower() not in result.text
    error(
        await c.post(LOGIN, content=json.dumps(valid), headers={"Content-Type": "text/plain"}),
        422,
        "COMMON_VALIDATION_ERROR",
    )
    error(
        await c.post(LOGIN, json=valid, headers={"Origin": "https://evil.test"}),
        403,
        "AUTH_ORIGIN_FORBIDDEN",
    )
    del c.headers["Origin"]
    error(
        await c.post(LOGIN, json=valid, headers={"Referer": "https://other.example.test/login"}),
        403,
        "AUTH_ORIGIN_FORBIDDEN",
    )
    assert identity(await c.post(LOGIN, json=valid, headers={"Referer": ORIGIN + "/login"}))


async def test_captcha_before_credentials_and_generic_failures(env, monkeypatch, capsys):
    c = env.c
    valid = await form(c)
    original = PasswordHasher.verify
    calls = []

    def observe(self, encoded, password):
        calls.append(encoded)
        return original(self, encoded, password)

    monkeypatch.setattr(PasswordHasher, "verify", observe)
    async with browser(env.options) as stranger:
        error(await stranger.post(LOGIN, json=valid), 400, "CAPTCHA_INVALID")
        await form(stranger)
        error(await stranger.post(LOGIN, json=valid), 400, "CAPTCHA_INVALID")
    error(await c.post(LOGIN, json=valid | {"captcha_id": str(uuid4())}), 400, "CAPTCHA_INVALID")
    error(await c.post(LOGIN, json=valid | {"captcha_code": "T4S8H"}), 400, "CAPTCHA_INVALID")
    error(await c.post(LOGIN, json=valid), 400, "CAPTCHA_INVALID")
    assert not calls and not await env.redis.keys("*:fail:*")
    messages = []
    for change in (
        {"username": "absent"},
        {"password": BAD},
        {"password": PASSWORD.strip()},
        {"username": "13900000001"},
        {},
    ):
        if not change:
            await update(env, "UPDATE admin_users SET status=0")
        body = await form(c, **change)
        calls.clear()
        messages.append(error(await c.post(LOGIN, json=body), 401, "AUTH_INVALID_CREDENTIALS"))
        assert calls and calls[-1].startswith("$argon2id$")
        error(await c.post(LOGIN, json=body), 400, "CAPTCHA_INVALID")
        assert SESSION not in c.cookies
    assert len(set(messages)) == 1
    logs = capsys.readouterr()
    for secret in (BAD, PASSWORD, CODE.lower(), c.cookies[BINDING], "13900000001", "$argon2id$"):
        assert secret not in logs.out + logs.err + messages[0]


async def test_limits_reset_and_source_isolation(env):
    c = env.c
    for index in range(5):
        body = await form(c, password=BAD, username="TESTER" if index % 2 else " tester ")
        error(await c.post(LOGIN, json=body), 401, "AUTH_INVALID_CREDENTIALS")
        [key] = await env.redis.keys("*:fail:login:*")
        assert b"tester" not in key and b"198.51." not in key
        assert int(await env.redis.get(key)) == index + 1
        if index == 0:
            assert 890 <= await env.redis.ttl(key) <= 900
            await env.redis.expire(key, 120)
        assert 0 < await env.redis.ttl(key) <= 120
    blocked = await c.post(LOGIN, json=await form(c))
    error(blocked, 429, "COMMON_RATE_LIMITED")
    assert 0 < int(blocked.headers["retry-after"]) <= 120
    error(
        await c.post(LOGIN, json=await form(c, username="other")), 401, "AUTH_INVALID_CREDENTIALS"
    )
    async with browser(env.options, ip="198.51.100.18") as other:
        error(
            await other.post(LOGIN, json=await form(other, password=BAD)),
            401,
            "AUTH_INVALID_CREDENTIALS",
        )
        assert len(await env.redis.keys("*:fail:login:*")) == 3
        await login(other)
        assert len(await env.redis.keys("*:fail:login:*")) == 2 and await env.redis.exists(key)
    await env.redis.pexpire(key, 1)
    await asyncio.sleep(0.03)
    await login(c)


async def test_source_limit_includes_wrong_captchas(env):
    c = env.c
    body = await form(c, captcha_code="Q2M3P")
    for n in range(30):
        response = await c.post(LOGIN, json=body, headers={"X-Forwarded-For": f"192.0.2.{n + 1}"})
        error(response, 400, "CAPTCHA_INVALID")
    [key] = await env.redis.keys("*:rate:login:*")
    assert 50 <= await env.redis.ttl(key) <= 60
    result = await c.post(LOGIN, json=await form(c))
    error(result, 429, "COMMON_RATE_LIMITED")
    assert 0 < int(result.headers["retry-after"]) <= 60
    async with browser(env.options, ip="198.51.100.18") as other:
        await login(other)


async def test_password_verification_uses_same_snapshot(env, monkeypatch):
    body = await form(env.c)
    original = PasswordHasher.verify
    entered, release = threading.Event(), threading.Event()

    def delayed(self, encoded, password):
        if password == PASSWORD:
            entered.set()
            assert release.wait(12)
        return original(self, encoded, password)

    monkeypatch.setattr(PasswordHasher, "verify", delayed)
    task = asyncio.create_task(env.c.post(LOGIN, json=body))
    try:
        if await asyncio.to_thread(entered.wait, 4):
            await update(env, "UPDATE admin_users SET password_version=8, password_hash='changed'")
    finally:
        release.set()
        result = await task
    assert entered.is_set(), result.status_code
    if result.status_code == 401:
        error(result, 401, "AUTH_INVALID_CREDENTIALS")
    else:
        identity(result)
        inspect_token(env.c.cookies[SESSION], env.keys["active"])
        error(await env.c.get(CURRENT), 401, "AUTH_UNAUTHORIZED")


async def test_dependency_boundaries(env, instance, migrated):
    c = env.c
    raw, data = await login(c)
    valid = await form(c)
    instance.stop()
    try:
        error(await c.post(LOGIN, json=valid), 503, "AUTH_DEPENDENCY_UNAVAILABLE")
        assert identity(await c.get(CURRENT)) == data
        check(await c.delete(CURRENT, headers={"X-CSRF-Token": data["csrf_token"]}), 204)
        assert SESSION not in c.cookies
    finally:
        instance.restart()
    valid = await form(c)
    migrated.stop()
    try:
        error(await c.post(LOGIN, json=valid | {"captcha_code": "J2R3H"}), 400, "CAPTCHA_INVALID")
        error(await c.post(LOGIN, json=await form(c)), 503, "AUTH_DEPENDENCY_UNAVAILABLE")
        cookie = {"Cookie": SESSION + "=" + raw}
        error(await c.get(CURRENT, headers=cookie), 503, "AUTH_DEPENDENCY_UNAVAILABLE")
        check(await c.delete(CURRENT, headers=cookie | {"X-CSRF-Token": data["csrf_token"]}), 204)
    finally:
        migrated.start()
    assert identity(await c.get(CURRENT, headers=cookie)) == data
