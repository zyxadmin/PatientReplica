"""S2: real ASGI routes, signed credentials, MySQL and no external network services."""

import asyncio
import re
import secrets
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import hash_password
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.main import create_app
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import KeyRing
from tests.integration.rbac.test_access_contract import (
    BUSINESS,
    MI,
    PREFIX,
    READS,
    REQUIRES,
    SELF_ACCESS,
    SYSTEM,
    VIEW,
    permission_guard,
)
from tests.integration.rbac.test_rbac_migration import (
    account,
    isolated,  # noqa: F401
    seed_roles,
    sql,
    upgrade,
)
from tests.integration.rbac.test_rbac_migration import pytestmark as migration_marks

pytestmark = [*migration_marks, pytest.mark.asyncio]
ORIGIN = "https://admin.example.test"
PASSWORD = "Fixture-Only!934"
IDENTITY = {"id", "username", "real_name", "csrf_token", "expires_at"}


@pytest.fixture
def seeded(isolated):  # noqa: F811
    upgrade()
    sql(
        isolated,
        account(11),
        account(22),
        account(33),
        account(44, status=0),
        "UPDATE admin_users SET is_admin=1 WHERE id=33",
        """INSERT INTO medical_institution
        (id,institution_code,institution_name,institution_type,contact_phone,remark)
        VALUES(1,'MI000001','Demo',1,'13812345678','Private note')""",
        """INSERT INTO operation_logs
        (id,event_id,operator_id,operator_name,action,success,request_id,created_at)
        VALUES(1,UUID(),11,'Demo','auth.login',1,REPEAT('a',32),NOW(6))""",
    )
    seed_roles(isolated)
    sql(isolated, "DELETE FROM role_permissions")
    return isolated


@pytest_asyncio.fixture
async def api(seeded):
    # The only doubles are the external captcha/rate-limit store and log broker.
    guard = SimpleNamespace(
        hit=AsyncMock(return_value=0),
        consume=AsyncMock(return_value=True),
        issue=AsyncMock(return_value=str(uuid4())),
        login_delay=AsyncMock(return_value=0),
        login_failed=AsyncMock(return_value=0),
        login_succeeded=AsyncMock(),
    )
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = KeyRing(
        "test", private, {"test": private.public_key()}, "test", "admin", secrets.token_bytes(32)
    )
    cfg = seeded.model_copy(update={"trusted_origins": (ORIGIN,), "ods_storage_root": None})
    engine = create_engine(cfg)
    logs = []
    app = create_app(cfg)
    app.state.sessions = session_factory(engine)
    app.state.settings = cfg
    app.state.operation_publisher = SimpleNamespace(submit=logs.append)
    app.state.render_slots = asyncio.Semaphore(1)
    app.state.auth = Authentication(cfg, keys, app.state.sessions, guard, "", asyncio.Semaphore(1))
    calls = []

    def observe(conn, cursor, statement, params, context, many):
        calls.append((statement, params))

    def headers(uid, version=7):
        raw, user = keys.issue(uid, version)
        return {
            "Origin": ORIGIN,
            "Cookie": "__Host-pr_session=" + raw,
            "X-CSRF-Token": keys.csrf(user),
        }

    async def write(*statements):
        async with engine.begin() as db:
            for statement in statements:
                await db.execute(text(statement))

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN + PREFIX + "/"
        ) as client:
            yield SimpleNamespace(
                app=app,
                client=client,
                db=engine,
                admin=headers(33),
                user=headers(11),
                empty=headers(22),
                headers=headers,
                write=write,
                calls=calls,
                guard=guard,
                logs=logs,
                keys=keys,
            )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
        await engine.dispose()


def body(response, status=200, code="SUCCESS"):
    assert response.status_code == status, (response.request.url.path, response.status_code)
    payload = response.json()
    assert payload["request_id"] == response.headers["x-request-id"]
    assert payload["code"] == code
    if status >= 400:
        assert payload["data"] is None
    return payload["data"]


async def permissions(api, headers, expected, admin=False):
    response = await api.client.get(SELF_ACCESS, headers=headers)
    result = body(response)
    assert "no-store" in response.headers["cache-control"]
    assert result == {"is_admin": admin, "permissions": sorted(expected)}
    assert result["is_admin"] is admin


async def grant(api, role, *codes):
    async with api.db.begin() as db:
        await db.execute(
            text("INSERT INTO role_permissions(role_id,permission_code) VALUES (:role,:code)"),
            [{"role": role, "code": c} for c in codes],
        )


def concrete(path):
    if path == "/admin-users/{id}":
        return "/admin-users/11"
    return re.sub(r"\{\w+\}", "1", path)


async def invoke(api, verb, path, headers):
    kwargs = {}
    if path == "/admin-users" and verb == "POST":
        kwargs["json"] = {
            "username": "new_user",
            "real_name": "Demo",
            "phone": "13912345678",
            "captcha_id": str(uuid4()),
            "captcha_code": "ABC12",
        }
    elif path == MI and verb == "POST":
        kwargs["json"] = {"institution_name": "Extra", "institution_type": 1}
    elif path == MI + "/{id}" and verb == "PATCH":
        kwargs["json"] = {"remark": "Updated"}
    elif path.endswith("/status"):
        kwargs["json"] = {"status": 0}
    elif path.endswith("/void"):
        kwargs["json"] = {"void_reason": "Test"}
    elif path == "/ods/import-batches" and verb == "POST":
        headers = headers | {"Idempotency-Key": "test-batch"}
        kwargs["files"] = {"files": ("demo.xlsx", b"fixture")}
    elif path == "/ods/institution-options":
        kwargs["params"] = {"purpose": "filter"}
    return await api.client.request(verb, concrete(path), headers=headers, **kwargs)


async def test_administrator_enters_existing_routes(api):
    # No ODS storage is configured. Its existing business guard must still run for admins.
    for verb, path in sorted(SYSTEM | BUSINESS | READS):
        response = await invoke(api, verb, path, api.admin)
        if path == "/ods/institution-options":
            assert body(response)["items"] == [{"id": "1", "institution_name": "Demo"}]
        elif path.startswith("/ods/"):
            body(response, 503, "ODS_NOT_READY")
        else:
            body(response, 201 if verb == "POST" else 200)
    assert api.guard.issue.await_count == 1 and api.guard.consume.await_count == 1


async def test_full_business_selection_excludes_system_and_empty_user_denied(api):
    await grant(api, 10, *REQUIRES)
    denied = []
    audited = {
        ("POST", "/admin-users"): ("admin_users.create", 11),
        ("POST", MI): ("medical_institutions.create", 22),
        ("PATCH", MI + "/{id}"): ("medical_institutions.update", 22),
        ("PATCH", MI + "/{id}/status"): ("medical_institutions.disable", 22),
        ("POST", "/ods/import-batches"): ("ods.create_import_batch", 22),
        ("POST", "/ods/files/{file_id}/rescan"): ("ods.rescan_file", 22),
        ("POST", "/ods/files/{file_id}/retry-failed-rows"): ("ods.retry_failed_rows", 22),
        ("POST", "/ods/files/{file_id}/void"): ("ods.void_file", 22),
        ("POST", "/ods/import-batches/{batch_id}/void"): ("ods.void_import_batch", 22),
    }
    expected = {}
    for verb, path in sorted(SYSTEM | BUSINESS | READS):
        api.calls.clear()
        response = await invoke(api, verb, path, api.user if (verb, path) in SYSTEM else api.empty)
        if response.status_code != 403:
            denied.append((verb, path, response.status_code))
            continue
        body(response, 403, "AUTH_FORBIDDEN")
        if (verb, path) in audited:
            expected[response.headers["x-request-id"]] = audited[verb, path]
        assert sum("admin_users" in s.lower() for s, _ in api.calls) <= 1
        assert all(stmt.strip().lower().startswith("select") for stmt, _ in api.calls)
        assert not any(
            re.search(r"\b(operation_logs|medical_institution|raw_\w+)\b", s.lower())
            for s, _ in api.calls
        )
    assert not denied, denied
    api.guard.hit.assert_not_awaited()
    api.guard.issue.assert_not_awaited()
    api.guard.consume.assert_not_awaited()
    assert len(api.logs) == len(expected) == len(audited)
    assert {e.request_id: (e.action, e.operator_id) for e in api.logs} == expected
    for item in api.logs:
        assert not item.success and item.details.model_dump() == {
            "error_code": "AUTH_FORBIDDEN",
            "error_message": "无权访问",
        }
    await permissions(api, api.user, REQUIRES)


async def test_institution_read_grant_and_revoke_same_cookie(api):
    await grant(api, 10, VIEW)
    for path in (MI, MI + "/summary", MI + "/1"):
        data = body(await api.client.get(path, headers=api.user))
        if path == MI:
            assert data["total"] == 1 and data["items"][0]["contact_phone"] == "138****5678"
            assert "remark" not in data["items"][0]
        elif path.endswith("summary"):
            assert data == {"total": 1, "enabled_count": 1, "disabled_count": 0}
        else:
            assert data["contact_phone"] == "13812345678" and data["remark"] == "Private note"
            assert set(data) == {
                "id",
                "institution_code",
                "institution_name",
                "institution_type",
                "hospital_grade",
                "province",
                "city",
                "contact_name",
                "contact_phone",
                "status",
                "remark",
                "created_at",
                "updated_at",
            }
    await api.write("DELETE FROM role_permissions WHERE role_id=10")
    for path in (MI, MI + "/summary", MI + "/1", MI + "/999"):
        api.calls.clear()
        body(await api.client.get(path, headers=api.user), 403, "AUTH_FORBIDDEN")
        assert not any("medical_institution" in stmt.lower() for stmt, _ in api.calls)
    await grant(api, 10, "medical_institutions.create")
    body(await api.client.get(MI, headers=api.user), 403, "AUTH_FORBIDDEN")
    await grant(api, 10, VIEW)
    body(await api.client.get(MI, headers=api.user))
    assert not api.logs


async def test_role_union_and_identity_changes(api):
    await grant(api, 10, VIEW, "legacy.removed", "ods.upload")
    await grant(api, 11, VIEW, "medical_institutions.update")
    await grant(api, 20, "ods.view", "ods.view_records", "medical_institutions.change_status")
    # Missing prerequisites in one role cannot be supplied by another role.
    first = {VIEW, "medical_institutions.update"}
    second = {"ods.view", "ods.view_records"}
    await permissions(api, api.user, first | second)
    await permissions(api, api.empty, [])
    await permissions(api, api.admin, REQUIRES, True)
    await api.write("UPDATE roles SET status=0 WHERE id=11")
    await permissions(api, api.user, {VIEW} | second)
    await api.write(
        "UPDATE departments SET status=0 WHERE id=1", "UPDATE roles SET status=1 WHERE id=11"
    )
    await permissions(api, api.user, second)
    body(await api.client.get(MI, headers=api.user), 403, "AUTH_FORBIDDEN")
    await api.write("UPDATE departments SET status=1 WHERE id=1")
    await permissions(api, api.user, first | second)
    await api.write("UPDATE admin_users SET is_admin=1 WHERE id=11")
    await permissions(api, api.user, REQUIRES, True)
    body(await api.client.get("/operation-logs", headers=api.user))
    await api.write("UPDATE admin_users SET is_admin=0 WHERE id=11")
    await permissions(api, api.user, first | second)
    body(await api.client.get("/operation-logs", headers=api.user), 403, "AUTH_FORBIDDEN")
    await api.write(
        "DELETE FROM user_departments WHERE user_id=11",
        "INSERT INTO user_departments(user_id,department_id) VALUES(11,1)",
    )
    await permissions(api, api.user, [])


async def test_personal_session_without_roles(api):
    await api.write("DELETE FROM user_departments WHERE user_id=22")
    async with api.db.begin() as db:
        await db.execute(
            text("UPDATE admin_users SET password_hash=:encoded WHERE id=22"),
            {"encoded": hash_password(PASSWORD)},
        )
    login = {
        "username": "sample_22",
        "password": PASSWORD,
        "captcha_id": str(uuid4()),
        "captcha_code": "ABC12",
    }
    response = await api.client.post(
        "/sessions",
        headers={"Origin": ORIGIN, "Cookie": "__Host-pr_login_binding=fixture"},
        json=login,
    )
    identity = body(response)
    assert set(identity) == IDENTITY and identity["id"] == "22"
    raw = response.cookies["__Host-pr_session"]
    claims = jwt.decode(
        raw, api.keys.public["test"], algorithms=["RS256"], audience="admin", issuer="test"
    )
    assert set(claims) == {"iss", "aud", "sub", "iat", "exp", "jti", "pwd_ver"}
    headers = {
        "Origin": ORIGIN,
        "X-CSRF-Token": identity["csrf_token"],
        "Cookie": "__Host-pr_session=" + raw,
    }
    assert body(await api.client.get("/sessions/current", headers=headers)) == identity
    assert body(await api.client.get("/admin-users/me", headers=headers))["id"] == "22"
    assert (await api.client.delete("/sessions/current", headers=api.empty)).status_code == 204
    change = {"current_password": "wrong", "new_password": "Another-1234!"}
    path = "/admin-users/me/password"
    body(
        await api.client.patch(path, headers=headers, json=change), 403, "CURRENT_PASSWORD_INVALID"
    )
    change["current_password"] = PASSWORD
    changed = await api.client.patch(path, headers=headers, json=change)
    assert changed.status_code == 204 and "Max-Age=0" in changed.headers["set-cookie"]
    body(await api.client.get("/sessions/current", headers=headers), 401, "AUTH_UNAUTHORIZED")
    body(await api.client.get(MI, headers=headers), 401, "AUTH_UNAUTHORIZED")


async def test_authentication_precedes_authorization(api):
    for h in ({}, api.headers(11, 6), api.headers(44), api.headers(999)):
        for path in (MI, "/admin-users", "/operation-logs", "/ods/summary"):
            body(await api.client.get(path, headers=h), 401, "AUTH_UNAUTHORIZED")
    await api.write("UPDATE admin_users SET status=0 WHERE id=33")
    body(await api.client.get("/admin-users", headers=api.admin), 401, "AUTH_UNAUTHORIZED")
    for h in ({}, api.headers(11, 6), api.headers(44), api.admin):
        body(await api.client.get(SELF_ACCESS, headers=h), 401, "AUTH_UNAUTHORIZED")


async def test_security_failures_are_distinct(api, tmp_path):
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"ods_storage_root": tmp_path}
    )
    reads = []

    async def stream():
        reads.append(True)
        yield b"private-marker"

    api.calls.clear()
    errors = []
    for h, expected in [
        (api.admin | {"Origin": "https://other.example.test"}, "AUTH_ORIGIN_FORBIDDEN"),
        ({k: v for k, v in api.admin.items() if k != "X-CSRF-Token"}, "AUTH_CSRF_INVALID"),
        (api.admin | {"X-CSRF-Token": "wrong"}, "AUTH_CSRF_INVALID"),
        (api.user | {"X-CSRF-Token": api.admin["X-CSRF-Token"]}, "AUTH_CSRF_INVALID"),
    ]:
        for result in (
            await api.client.post("/registration-captchas", headers=h),
            await api.client.patch(
                "/admin-users/me/password",
                headers=h,
                json={"current_password": PASSWORD, "new_password": "Another-1234!"},
            ),
            await api.client.post(
                "/ods/import-batches",
                headers=h
                | {
                    "Content-Type": "multipart/form-data; boundary=probe",
                    "Idempotency-Key": "safe-probe",
                },
                content=stream(),
            ),
        ):
            if result.status_code != 403 or result.json()["code"] != expected:
                errors.append(
                    (result.request.url.path, expected, result.status_code, result.json()["code"])
                )
            else:
                body(result, 403, expected)
            assert "set-cookie" not in result.headers
    assert not reads and not list(tmp_path.iterdir())
    assert all(s.strip().lower().startswith("select") for s, _ in api.calls)
    assert not api.logs
    assert not errors, errors
    body(await api.client.post("/registration-captchas", headers=api.user), 403, "AUTH_FORBIDDEN")
    api.guard.hit.assert_not_awaited()
    api.guard.issue.assert_not_awaited()


async def test_authorization_store_failure_never_reuses_grant(api):
    await grant(api, 10, VIEW)
    body(await api.client.get(MI, headers=api.user))
    failed = []

    def fail(conn, cursor, statement, params, context, many):
        if "role_permissions" in statement.lower():
            failed.append(True)
            raise SQLAlchemyError("isolated access failure")

    event.listen(api.db.sync_engine, "before_cursor_execute", fail)
    try:
        for path in (MI, SELF_ACCESS):
            api.calls.clear()
            response = await api.client.get(path, headers=api.user)
            assert response.status_code == 503 and response.json()["data"] is None
            assert not any("medical_institution" in s.lower() for s, _ in api.calls)
        assert len(failed) == 2
    finally:
        event.remove(api.db.sync_engine, "before_cursor_execute", fail)
    body(await api.client.get(MI, headers=api.user))


async def test_two_checks_share_one_request_only(api):
    guard = permission_guard()
    update = "medical_institutions.update"
    path = "/two-checks"

    @api.app.get(PREFIX + path, dependencies=[Depends(guard(VIEW)), Depends(guard(update))])
    async def checked():
        return {"ok": True}

    await grant(api, 10, VIEW, update)
    for status in (200, 403):
        api.calls.clear()
        response = await api.client.get(path, headers=api.user)
        if status == 200:
            assert response.status_code == 200 and response.json() == {"ok": True}
        else:
            body(response, 403, "AUTH_FORBIDDEN")
        for table in ("admin_users", "role_permissions"):
            assert sum(table in s.lower() for s, _ in api.calls) == 1
        if status == 200:
            await api.write(
                "DELETE FROM role_permissions WHERE permission_code='medical_institutions.update'"
            )


async def test_permission_query_budget(api):
    await grant(api, 10, VIEW)
    for phase, headers, budget in (
        ("admin", api.admin, 1),
        ("single", api.user, 2),
        ("many", api.user, 2),
    ):
        if phase == "many":
            async with api.db.begin() as db:
                ids = [{"id": i} for i in range(101, 133)]
                await db.execute(
                    text("INSERT INTO roles(id,department_id,name) VALUES(:id,1,CONCAT('R',:id))"),
                    ids,
                )
                await db.execute(
                    text("INSERT INTO user_roles(user_id,department_id,role_id) VALUES(11,1,:id)"),
                    ids,
                )
                await db.execute(
                    text(
                        "INSERT INTO role_permissions(role_id,permission_code) "
                        "VALUES(:id,'medical_institutions.view')"
                    ),
                    ids,
                )
        api.calls.clear()
        start = perf_counter()
        body(await api.client.get(MI + "/summary", headers=headers))
        elapsed = perf_counter() - start
        queries = [(s, p) for s, p in api.calls if s.strip().lower().startswith(("select", "with"))]
        auth = [(s, p) for s, p in queries if "medical_institution" not in s.lower()]
        assert len(queries) == len(auth) + 1
        assert any("admin_users" in s.lower() for s, _ in auth)
        assert len(auth) <= budget
        grants = [(s, p) for s, p in auth if "role_permissions" in s.lower()]
        print(phase, "auth statements", len(auth), "request ms", round(elapsed * 1000, 2))
        assert len(grants) == int(phase != "admin")
        for statement, params in grants:
            async with api.db.connect() as db:
                plan = await db.exec_driver_sql("EXPLAIN " + statement, params)
                print(
                    "plan",
                    [
                        (row["table"], row["type"], row["key"], row["rows"])
                        for row in plan.mappings()
                    ],
                )
    api.guard.hit.assert_not_awaited()
