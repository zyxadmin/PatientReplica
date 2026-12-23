"""S3 account writes, request boundaries and RabbitMQ audit."""

from uuid import uuid4

import pytest
from argon2 import PasswordHasher
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError

from app.main import create_app
from tests.integration.rbac.test_access_contract import PREFIX, SELF_ACCESS
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = marks
USERS = "/admin-users"
LOGS = "/operation-logs"
EDIT = USERS + "/11"
STATUS = EDIT + "/status"
CREATE = "admin_users.create"
GRANT = "admin_users.grant_admin"
REVOKE = "admin_users.revoke_admin"
UPDATE = "admin_users.update"
ENABLE = "admin_users.enable"
DISABLE = "admin_users.disable"
ROW = {
    "departments",
    "id",
    "username",
    "real_name",
    "phone",
    "email",
    "status",
    "created_by",
    "created_by_name",
    "created_at",
    "version",
    "is_admin",
}
DETAIL = ROW | {"updated_at", "password_updated_at", "memberships"}


def registration():
    return dict(
        username="new_member",
        real_name="New Demo",
        phone="13822223333",
        email="new@example.org",
        captcha_id=str(uuid4()),
        captcha_code="HQ831",
    )


def test_s3_contract():
    doc = create_app().openapi()
    paths = doc["paths"]
    schemas = doc["components"]["schemas"]
    for suffix, fields in (
        ("", {"real_name", "phone", "email", "is_admin", "version", "memberships"}),
        ("/status", {"status", "version"}),
    ):
        item = paths.get(PREFIX + USERS + "/{id}" + suffix, {})
        assert "patch" in item and "delete" not in item
        op = item["patch"]
        assert op["security"] == [{"AdminSession": []}]
        assert {"200", "401", "403", "404", "409", "422", "503"} <= op["responses"].keys()
        assert any(
            p["in"] == "header" and p["name"].lower() == "x-csrf-token" and p["required"]
            for p in op["parameters"]
        )
        ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        model = schemas[ref.split("/")[-1]]
        assert set(model["properties"]) == fields and model["additionalProperties"] is False
        assert set(model["required"]) == (fields if suffix else {"version"})
    assert schemas["Registration"]["properties"]["is_admin"]["default"] is False
    assert "memberships" in schemas["Registration"]["properties"]
    for name, expected in [("AdminRow", ROW), ("AdminDetail", DETAIL)]:
        assert set(schemas[name]["properties"]) == expected


async def rows(api, query, **params):
    async with api.db.connect() as db:
        return (await db.execute(text(query), params)).mappings().all()


async def state(api):
    return [
        await rows(api, f"SELECT * FROM {table} ORDER BY 1,2")
        for table in ("admin_users", "operation_logs", "user_departments", "user_roles")
    ]


def messages(api, response, actions, success):
    rid = response.headers["x-request-id"]
    events = [e for e in api.logs if e.request_id == rid]
    assert sorted(e.action for e in events) == sorted(actions)
    assert len(set(e.event_id for e in events)) == len(actions)
    assert all(e.operator_id == 33 and e.success is success for e in events)
    return events


async def audit(api, response, uid, actions, *sensitive):
    events = messages(api, response, actions, True)
    assert not await rows(
        api,
        "SELECT id FROM operation_logs WHERE request_id=:rid",
        rid=response.headers["x-request-id"],
    )
    for e in events:
        payload = e.details.model_dump(exclude_none=True)
        assert payload["id"] == str(uid)
        if e.action == CREATE:
            assert set(payload) <= {"id", "username", "real_name"}
        else:
            assert set(payload) <= {"id", "changed_fields", "is_admin", "status"}
        if e.action == UPDATE:
            assert set(payload["changed_fields"]) == {"real_name", "phone", "email"}
        if e.action in {GRANT, REVOKE}:
            assert payload["is_admin"] is (e.action == GRANT)
        if e.action in {ENABLE, DISABLE}:
            assert payload["status"] == int(e.action == ENABLE)
        output = e.model_dump_json()
        for value in (
            *sensitive,
            api.admin["Cookie"].split("=", 1)[1],
            api.admin["X-CSRF-Token"],
            "$argon2",
            "fixture-hash",
            "password",
            "captcha",
        ):
            assert value not in output


@pytest.mark.asyncio
@pytest.mark.parametrize("admin", [False, True])
async def test_create_and_audit(api, admin):
    data = registration()
    if admin:
        data["is_admin"] = True
    response = await api.client.post(USERS, headers=api.admin, json=data)
    new = body(response, 201)
    assert set(new) == {"id", "username", "initial_password"}
    assert "no-store" in response.headers["cache-control"] and "set-cookie" not in response.headers
    api.guard.consume.assert_awaited_once()
    [user] = await rows(api, "SELECT * FROM admin_users WHERE id=:uid", uid=new["id"])
    assert (user["is_admin"], user["version"], user["created_by"]) == (admin, 1, 33)
    assert PasswordHasher().verify(user["password_hash"], new["initial_password"])
    await audit(
        api,
        response,
        new["id"],
        [CREATE, GRANT] if admin else [CREATE],
        new["initial_password"],
        data["captcha_id"],
        data["captcha_code"],
        data["phone"],
        data["email"],
    )
    detail = body(await api.client.get(USERS + "/" + new["id"], headers=api.admin))
    assert set(detail) == DETAIL and detail["is_admin"] is admin and detail["version"] == 1
    h = api.headers(int(new["id"]), user["password_version"])
    assert body(await api.client.get(SELF_ACCESS, headers=h))["is_admin"] is admin
    before = await state(api)
    for field in ("username", "email", "phone"):
        other = registration() | {
            "username": "another_user",
            "email": "other@example.org",
            "phone": "13822224444",
        }
        # Set the duplicate last, including username and phone.
        other[field] = data[field]
        body(
            await api.client.post(USERS, headers=api.admin, json=other),
            409,
            field.upper() + "_CONFLICT",
        )
    assert await state(api) == before


@pytest.mark.asyncio
async def test_edit_grant_revoke_and_stale_version(api):
    data = dict(
        real_name="Changed", phone="13821234567", email="test@example.org", is_admin=True, version=1
    )
    before = await state(api)
    response = await api.client.patch(EDIT, headers=api.admin, json=data)
    result = body(response)
    assert result["version"] == 2 and result["id"] == "11"
    detail = body(await api.client.get(EDIT, headers=api.admin))
    assert set(detail) == DETAIL and detail["version"] == 2
    assert all(detail[k] == v for k, v in data.items() if k != "version")
    assert body(await api.client.get(SELF_ACCESS, headers=api.user))["is_admin"] is True
    await audit(
        api,
        response,
        11,
        [UPDATE, GRANT],
        data["email"],
        data["phone"],
        "13900000011",
        "u11@example.test",
    )
    await api.write("UPDATE admin_users SET email='other@example.org' WHERE id=22")
    after = await state(api)
    assert before[2:] == after[2:]
    for field, duplicate in [("phone", "13900000022"), ("email", "other@example.org")]:
        conflict = await api.client.patch(
            EDIT, headers=api.admin, json={field: duplicate, "version": 2}
        )
        body(conflict, 409, field.upper() + "_CONFLICT")
        messages(api, conflict, [UPDATE], False)
        assert await state(api) == after
    for path, payload in ((EDIT, {"real_name": "Lost"}), (STATUS, {"status": 0})):
        stale = await api.client.patch(path, headers=api.admin, json=payload | {"version": 1})
        body(stale, 409, "VERSION_CONFLICT")
        messages(api, stale, [UPDATE if path == EDIT else DISABLE], False)
    assert await state(api) == after
    response = await api.client.patch(
        EDIT, headers=api.admin, json={"is_admin": False, "version": 2}
    )
    assert body(response)["version"] == 3
    await audit(api, response, 11, [REVOKE])
    assert body(await api.client.get(SELF_ACCESS, headers=api.user))["is_admin"] is False
    body(await api.client.get(USERS, headers=api.user), 403, "AUTH_FORBIDDEN")
    page = body(await api.client.get(USERS, headers=api.admin))
    row = next(x for x in page["items"] if x["id"] == "11")
    assert set(row) == ROW and row["version"] == 3 and row["is_admin"] is False
    assert (await state(api))[2:] == before[2:]


@pytest.mark.asyncio
async def test_status_invalidation_and_self_protection(api):
    # A disabled administrator must not count as a second active administrator.
    await api.write("UPDATE admin_users SET is_admin=1 WHERE id=44")
    for sole in (True, False):
        before = await state(api)
        for suffix, data in [("", {"is_admin": False}), ("/status", {"status": 0})]:
            response = await api.client.patch(
                USERS + "/33" + suffix, headers=api.admin, json={"version": 1} | data
            )
            assert response.status_code == 409
            assert response.json()["code"] in (
                {"LAST_ACTIVE_ADMIN", "SELF_ADMIN_CHANGE_FORBIDDEN"}
                if sole
                else {"SELF_ADMIN_CHANGE_FORBIDDEN"}
            )
            messages(api, response, [DISABLE if suffix else REVOKE], False)
        assert await state(api) == before
        if sole:
            await api.write("UPDATE admin_users SET is_admin=1 WHERE id=11")
    for version, status, action in [(1, 0, DISABLE), (2, 1, ENABLE)]:
        response = await api.client.patch(
            STATUS, headers=api.admin, json={"version": version, "status": status}
        )
        assert body(response)["version"] == version + 1
        await audit(api, response, 11, [action])
        [target] = await rows(
            api, "SELECT status,password_version,version FROM admin_users WHERE id=11"
        )
        assert tuple(target.values()) == (status, 8, version + 1)
        body(await api.client.get(SELF_ACCESS, headers=api.user), 401, "AUTH_UNAUTHORIZED")
    body(await api.client.get(USERS, headers=api.headers(11, 8)))


@pytest.mark.asyncio
async def test_boundaries_and_no_side_effects(api):
    before = await state(api)
    for path, edit in ((EDIT, {"is_admin": True}), (STATUS, {"status": 0})):
        valid = edit | {"version": 1}
        for headers, status, code in [
            ({}, 401, "AUTH_UNAUTHORIZED"),
            (api.headers(33, 6), 401, "AUTH_UNAUTHORIZED"),
            (api.user, 403, "AUTH_FORBIDDEN"),
            (api.admin | {"Origin": "https://invalid.example"}, 403, "AUTH_ORIGIN_FORBIDDEN"),
            (api.admin | {"X-CSRF-Token": "bad"}, 403, "AUTH_CSRF_INVALID"),
        ]:
            body(await api.client.patch(path, headers=headers, json=valid), status, code)
        missing = path.replace("/11", "/999")
        body(await api.client.patch(missing, headers=api.user, json=valid), 403, "AUTH_FORBIDDEN")
        body(
            await api.client.patch(missing, headers=api.admin, json=valid),
            404,
            "ADMIN_USER_NOT_FOUND",
        )
        for extra in [
            edit,
            valid | {"version": 0},
            valid | {"version": True},
            valid | {"password": "hidden"},
            valid | {"memberships": [] if path == STATUS else None},
            valid | {"username": "bad_name"},
            valid | {"created_by": "33"},
            valid | ({"status": 0} if path == EDIT else {"is_admin": True}),
        ]:
            assert (await api.client.patch(path, headers=api.admin, json=extra)).status_code == 422
    for extra in [
        {"is_admin": 1},
        {"is_admin": "false"},
        {"status": 0},
        {"memberships": None},
        {"password": "hidden"},
        {"version": 1},
    ]:
        assert (
            await api.client.post(USERS, headers=api.admin, json=registration() | extra)
        ).status_code == 422
    assert not any(e.success for e in api.logs)
    api.guard.consume.assert_not_awaited()
    assert await state(api) == before


@pytest.mark.asyncio
async def test_legacy_log_reader(api):
    await api.write("""INSERT INTO operation_logs
        (id,event_id,operator_id,operator_name,action,success,request_id,created_at,details)
        VALUES(2,UUID(),33,'Demo','admin_users.create',1,REPEAT('b',32),NOW(6),
        JSON_OBJECT('id','11','username','sample_11','real_name','Demo'))""")
    old = body(await api.client.get(LOGS + "/2", headers=api.admin))
    assert old["details"] == {"id": "11", "username": "sample_11", "real_name": "Demo"}


@pytest.mark.asyncio
async def test_account_commit_before_publication_and_rollback_before_failure(api):
    timeline = []

    def commit(conn):
        timeline.append("commit")

    def rollback(conn):
        timeline.append("rollback")

    def submit(message):
        timeline.append(message.success)
        api.logs.append(message)

    api.app.state.operation_publisher.submit = submit
    sync = api.db.sync_engine
    event.listen(sync, "commit", commit)
    event.listen(sync, "rollback", rollback)
    try:
        data = registration()
        response = await api.client.post(USERS, headers=api.admin, json=data)
        body(response, 201)
        assert timeline[-2:] == ["commit", True]
        messages(api, response, [CREATE], True)
        before = await state(api)
        timeline.clear()
        duplicate = await api.client.post(USERS, headers=api.admin, json=registration())
        body(duplicate, 409, "USERNAME_CONFLICT")
        assert timeline[-2:] == ["rollback", False]
        [failure] = messages(api, duplicate, [CREATE], False)
        assert failure.details.model_dump() == {
            "error_code": "USERNAME_CONFLICT",
            "error_message": "账号资料已被使用",
        }
        assert await state(api) == before
    finally:
        event.remove(sync, "commit", commit)
        event.remove(sync, "rollback", rollback)


@pytest.mark.asyncio
async def test_publisher_offline_warns_without_changing_results(api, monkeypatch):
    from unittest.mock import Mock

    from app.modules.operation_logs import publisher

    warning = Mock()
    monkeypatch.setattr(publisher.logger, "warning", warning)
    api.app.state.operation_publisher = publisher.Publisher()
    data = registration()
    response = await api.client.post(USERS, headers=api.admin, json=data)
    created = body(response, 201)
    [user] = await rows(api, "SELECT username FROM admin_users WHERE id=:uid", uid=created["id"])
    assert user["username"] == data["username"]
    failed = await api.client.post(USERS, headers=api.admin, json=registration())
    body(failed, 409, "USERNAME_CONFLICT")
    notices = [
        call.kwargs["extra"]["fields"]
        for call in warning.call_args_list
        if call.args == ("operation_log_unavailable",)
    ]
    assert {n["request_id"] for n in notices if n["stage"] == "offline"} == {
        r.headers["x-request-id"] for r in (response, failed)
    }
    assert all(
        secret not in str(notices)
        for secret in [data["phone"], data["captcha_code"], created["initial_password"]]
    )
    assert not await rows(api, "SELECT id FROM operation_logs WHERE id<>1")


@pytest.mark.asyncio
async def test_commit_ack_lost_is_not_a_business_failure(api, monkeypatch):
    from unittest.mock import Mock

    from app.core.logging import logger

    dialect = api.db.sync_engine.dialect
    commit = dialect.do_commit
    lost = []

    def lose_ack(connection):
        commit(connection)
        if not lost:
            lost.append(True)
            raise SQLAlchemyError("commit-confirmation-lost")

    warning = Mock()
    error = Mock()
    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", lose_ack)
        patch.setattr(logger, "warning", warning)
        patch.setattr(logger, "error", error)
        data = registration()
        response = await api.client.post(USERS, headers=api.admin, json=data)
    assert lost and response.status_code == 503
    assert response.json()["data"] is None
    async with api.db.connect() as db:
        assert (
            await db.scalar(text("SELECT COUNT(*) FROM admin_users WHERE username='new_member'"))
            == 1
        )
    assert not api.logs
    notices = warning.call_args_list + error.call_args_list
    assert any(
        call.kwargs.get("extra", {}).get("fields", {}).get("request_id")
        == response.headers["x-request-id"]
        for call in notices
    )
    for secret in (data["phone"], data["captcha_code"], data["email"], "commit-confirmation-lost"):
        assert secret not in str(notices) + response.text
