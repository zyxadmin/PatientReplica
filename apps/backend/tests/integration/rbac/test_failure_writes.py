"""Audit business outcomes at the HTTP/publisher boundary, with real MySQL transactions."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import logger
from app.core.security import hash_password
from app.modules.medical_institutions import repository, router
from tests.integration.rbac.management_checks import lose_ack, observe, snapshot
from tests.integration.rbac.test_access_contract import MI
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body, grant
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import EDIT, STATUS, USERS, registration, rows
from tests.integration.rbac.test_admin_locking import cancel, waiting
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]
PASSWORD = "/admin-users/me/password"
CHANGE = "admin_users.change_own_password"
CREATE = "medical_institutions.create"
DATA = {"institution_name": "Test clinic", "institution_type": 1, "remark": "private-marker"}
CURRENT = "Example-Safe-489!"
NEW = "New-Example-578!"
SECRET = {"current_password": CURRENT, "new_password": NEW}
V = {"version": 99}


def failures(api, response, actor, actions, code, message):
    rid = response.headers["x-request-id"]
    batch = [e for e in api.logs if e.request_id == rid]
    assert sorted(e.action for e in batch) == sorted(actions)
    assert len({e.event_id for e in api.logs}) == len(api.logs)
    for item in batch:
        assert item.success is False and item.operator_id == actor and item.operator_name == "Demo"
        assert item.details.model_dump() == {"error_code": code, "error_message": message}
        wire = item.model_dump_json()
        for private in (
            CURRENT,
            NEW,
            "private-marker",
            "fixture-hash",
            "$argon2",
            "13822223333",
            "HQ831",
            "new@example.org",
            "Test clinic",
        ):
            assert private not in wire
    assert not any(
        "operation_logs" in statement.lower()
        and statement.lower().lstrip().startswith(("insert", "update", "delete"))
        for statement, _ in api.calls
    )


async def test_account_atomic_failures(api):
    before = await snapshot(api)
    stale = await api.client.patch(
        EDIT,
        headers=api.admin,
        json=V | {"real_name": "Lost", "is_admin": True, "memberships": []},
    )
    body(stale, 409, "VERSION_CONFLICT")
    data = registration() | {
        "is_admin": True,
        "memberships": [{"department_id": "1", "role_ids": ["20"]}],
    }
    with observe(api) as trace:
        invalid = await api.client.post(USERS, headers=api.admin, json=data)
    body(invalid, 422, "INVALID_ROLE")
    assert await snapshot(api) == before
    assert trace[-4:] == ["rollback", False, False, False]
    common = ["admin_users.grant_admin", "admin_users.update_memberships"]
    failures(
        api,
        stale,
        33,
        ["admin_users.update", *common],
        "VERSION_CONFLICT",
        "数据已更新，请刷新后重试",
    )
    failures(
        api,
        invalid,
        33,
        ["admin_users.create", *common],
        "INVALID_ROLE",
        "角色不存在、已停用、所属部门停用或不匹配",
    )
    assert len(api.logs) == 6


async def test_account_protection_and_status(api):
    before = await snapshot(api)
    denied = await api.client.patch(
        USERS + "/33",
        headers=api.admin,
        json={"version": 1, "is_admin": False, "memberships": [], "real_name": "Lost"},
    )
    body(denied, 409, "LAST_ACTIVE_ADMIN")
    states = [
        await api.client.patch(STATUS, headers=api.admin, json=V | {"status": s}) for s in (0, 1)
    ]
    for response in states:
        body(response, 409, "VERSION_CONFLICT")
    assert await snapshot(api) == before
    failures(
        api,
        denied,
        33,
        ["admin_users.update", "admin_users.revoke_admin", "admin_users.update_memberships"],
        "LAST_ACTIVE_ADMIN",
        "至少保留一名有效管理员",
    )
    for response, action in zip(states, ("disable", "enable"), strict=True):
        failures(
            api,
            response,
            33,
            ["admin_users." + action],
            "VERSION_CONFLICT",
            "数据已更新，请刷新后重试",
        )
    assert len(api.logs) == 5


@pytest.mark.parametrize("root,uid,name", [("departments", "1", "D1"), ("roles", "10", "R1")])
async def test_directory_actions(api, root, uid, name):
    base = "/" + root
    path = base + "/" + uid
    before = await snapshot(api)
    data = {"name": name} | ({"department_id": "1"} if root == "roles" else {})
    duplicate = await api.client.post(base, headers=api.admin, json=data)
    body(duplicate, 409, "NAME_CONFLICT")
    stale = await api.client.patch(path, headers=api.admin, json=V | {"name": "Lost", "status": 0})
    enable = await api.client.patch(path, headers=api.admin, json=V | {"status": 1})
    for result in (stale, enable):
        body(result, 409, "VERSION_CONFLICT")
    occupied = await api.client.delete(path + "?version=1", headers=api.admin)
    code, reason = (
        ("ROLE_IN_USE", "角色仍有成员")
        if root == "roles"
        else ("DEPARTMENT_IN_USE", "部门仍有成员或角色")
    )
    body(occupied, 409, code)
    assert await snapshot(api) == before
    failures(api, duplicate, 33, [root + ".create"], "NAME_CONFLICT", "名称已被使用")
    failures(
        api,
        stale,
        33,
        [root + ".update", root + ".disable"],
        "VERSION_CONFLICT",
        "数据已更新，请刷新后重试",
    )
    failures(api, enable, 33, [root + ".enable"], "VERSION_CONFLICT", "数据已更新，请刷新后重试")
    failures(api, occupied, 33, [root + ".delete"], code, reason)
    assert len(api.logs) == 5


async def test_permission_dependencies(api):
    before = await snapshot(api)
    result = await api.client.put(
        "/roles/10/permissions",
        headers=api.admin,
        json={"version": 1, "permission_codes": ["ods.upload"]},
    )
    body(result, 422, "PERMISSION_REQUIRED")
    assert "ods.view" in result.text
    assert await snapshot(api) == before
    failures(api, result, 33, ["roles.update_permissions"], "PERMISSION_REQUIRED", "缺少前置权限")


async def test_verified_validation_and_exclusions(api):
    before = await snapshot(api)
    for headers, status, code in [
        ({}, 401, "AUTH_UNAUTHORIZED"),
        (api.headers(11, 6), 401, "AUTH_UNAUTHORIZED"),
        (api.headers(44), 401, "AUTH_UNAUTHORIZED"),
        (api.admin | {"Origin": "https://bad.example"}, 403, "AUTH_ORIGIN_FORBIDDEN"),
        (api.admin | {"X-CSRF-Token": "bad"}, 403, "AUTH_CSRF_INVALID"),
    ]:
        body(await api.client.post(MI, headers=headers, json=DATA), status, code)
    body(await api.client.get(MI, headers=api.user), 403, "AUTH_FORBIDDEN")
    body(
        await api.client.patch(MI + "/1/status", headers=api.admin, json={"status": 2}),
        422,
        "COMMON_VALIDATION_ERROR",
    )
    body(await api.client.patch(MI + "/1/status", headers=api.admin, json={"status": 1}))
    body(await api.client.patch(EDIT, headers=api.admin, json={"real_name": "Demo", "version": 1}))
    assert not api.logs
    bad = [
        await api.client.post(MI, headers=api.admin, json=DATA | {"institution_type": -1}),
        await api.client.post(
            USERS, headers=api.admin, json=registration() | {"password": "private-marker"}
        ),
        await api.client.put("/roles/10/permissions", headers=api.admin, json={"version": 1}),
        await api.client.patch(PASSWORD, headers=api.user, json=SECRET | {"new_password": "x"}),
    ]
    for response in bad:
        body(response, 422, "COMMON_VALIDATION_ERROR")
    assert await snapshot(api) == before
    api.guard.hit.assert_not_awaited()
    api.guard.consume.assert_not_awaited()
    for response, action in zip(
        bad, [CREATE, "admin_users.create", "roles.update_permissions", CHANGE], strict=True
    ):
        failures(
            api,
            response,
            11 if action == CHANGE else 33,
            [action],
            "COMMON_VALIDATION_ERROR",
            "参数校验失败",
        )
    assert len(api.logs) == 4


async def test_denied_edit_cannot_reveal_target(api):
    before = await snapshot(api)
    attempts = []
    for uid in ("22", "999"):
        result = await api.client.patch(
            f"{USERS}/{uid}",
            headers=api.user,
            json={"is_admin": True, "version": 1, "memberships": []},
        )
        body(result, 403, "AUTH_FORBIDDEN")
        attempts.append(result)
    assert await snapshot(api) == before
    for result in attempts:
        failures(
            api,
            result,
            11,
            ["admin_users.grant_admin", "admin_users.update_memberships"],
            "AUTH_FORBIDDEN",
            "无权访问",
        )
    assert len(api.logs) == 4


async def test_revoke_during_institution_write(api):
    await grant(api, 10, CREATE)
    async with api.db.begin() as db:
        await db.execute(text("SELECT id FROM admin_users WHERE id=11 FOR UPDATE"))
        await db.execute(text("DELETE FROM role_permissions WHERE role_id=10"))
        api.calls.clear()
        task = asyncio.create_task(api.client.post(MI, headers=api.user, json=DATA))
        try:
            await waiting(api, task)
        except BaseException:
            await cancel(task)
            raise
    response = await asyncio.wait_for(task, 10)
    body(response, 403, "AUTH_FORBIDDEN")
    assert not any("medical_institution" in sql.lower() for sql, _ in api.calls)
    assert await rows(api, "SELECT id FROM medical_institution") == [{"id": 1}]
    failures(api, response, 11, [CREATE], "AUTH_FORBIDDEN", "无权访问")
    assert len(api.logs) == 1


async def test_institution_conflicts_and_status(api):
    before = await rows(api, "SELECT * FROM medical_institution")
    with observe(api) as trace:
        duplicate = await api.client.post(
            MI, headers=api.admin, json=DATA | {"institution_name": "Demo"}
        )
    body(duplicate, 409, "INSTITUTION_NAME_CONFLICT")
    attempts = []
    for suffix, data, action in [
        ("", {"remark": "private-marker"}, "update"),
        ("/status", {"status": 1}, "enable"),
        ("/status", {"status": 0}, "disable"),
    ]:
        res = await api.client.patch(MI + "/999" + suffix, headers=api.admin, json=data)
        body(res, 404, "INSTITUTION_NOT_FOUND")
        attempts.append((res, action))
    assert await rows(api, "SELECT * FROM medical_institution") == before
    assert trace[-2:] == ["rollback", False]
    failures(api, duplicate, 33, [CREATE], "INSTITUTION_NAME_CONFLICT", "医疗机构名称已存在")
    for res, action in attempts:
        failures(
            api,
            res,
            33,
            ["medical_institutions." + action],
            "INSTITUTION_NOT_FOUND",
            "医疗机构不存在",
        )
    assert len(api.logs) == 4


async def test_institution_retry_only_final_outcome(api, monkeypatch):
    # Keep the real unique index, force an out-of-date code preview.
    latest = AsyncMock(side_effect=["MI000000", "MI000001", *(["MI000000"] * 3)])
    monkeypatch.setattr(repository, "latest_code", latest)
    with observe(api) as trace:
        result = await api.client.post(MI, headers=api.admin, json=DATA)
    assert body(result, 201)["institution_code"] == "MI000002"
    assert latest.await_count == 2 and trace[-2:] == ["commit", True]
    [saved] = api.logs
    assert (
        saved.success
        and saved.action == CREATE
        and saved.request_id == result.headers["x-request-id"]
    )
    failed = await api.client.post(
        MI, headers=api.admin, json=DATA | {"institution_name": "Other clinic"}
    )
    body(failed, 503, "INSTITUTION_UNAVAILABLE")
    assert latest.await_count == 5
    assert len(await rows(api, "SELECT id FROM medical_institution")) == 2
    failures(api, failed, 33, [CREATE], "INSTITUTION_UNAVAILABLE", "医疗机构服务暂不可用")
    assert len(api.logs) == 2


async def set_password(api):
    async with api.db.begin() as db:
        await db.execute(
            text("UPDATE admin_users SET password_hash=:value WHERE id=11"),
            {"value": hash_password(CURRENT)},
        )


async def test_password_failure_and_success(api):
    await set_password(api)
    before = await snapshot(api)
    wrong = await api.client.patch(
        PASSWORD, headers=api.user, json=SECRET | {"current_password": "private-marker"}
    )
    body(wrong, 403, "CURRENT_PASSWORD_INVALID")
    same = await api.client.patch(
        PASSWORD, headers=api.user, json=SECRET | {"new_password": CURRENT}
    )
    body(same, 400, "PASSWORD_UNCHANGED")
    assert await snapshot(api) == before and "set-cookie" not in wrong.headers
    with observe(api) as trace:
        success = await api.client.patch(PASSWORD, headers=api.user, json=SECRET)
    assert success.status_code == 204 and "set-cookie" in success.headers
    assert trace[-2:] == ["commit", True]
    assert await rows(api, "SELECT password_version FROM admin_users WHERE id=11") == [
        {"password_version": 8}
    ]
    failures(api, wrong, 11, [CHANGE], "CURRENT_PASSWORD_INVALID", "当前密码错误")
    failures(api, same, 11, [CHANGE], "PASSWORD_UNCHANGED", "请设置不同的新密码")
    assert len(api.logs) == 3
    saved = api.logs[-1]
    assert saved.success and saved.action == CHANGE and saved.details is None
    assert saved.request_id == success.headers["x-request-id"]


@pytest.mark.parametrize("password", [True, False])
async def test_unknown_commit_only_warns(api, monkeypatch, password):
    if password:
        await set_password(api)
    with lose_ack(api, monkeypatch) as warning:
        if password:
            response = await api.client.patch(PASSWORD, headers=api.user, json=SECRET)
        else:
            response = await api.client.post(MI, headers=api.admin, json=DATA)
        body(
            response, 503, "AUTH_DEPENDENCY_UNAVAILABLE" if password else "INSTITUTION_UNAVAILABLE"
        )
        if password:
            assert await rows(api, "SELECT password_version FROM admin_users WHERE id=11") == [
                {"password_version": 8}
            ]
        else:
            assert len(await rows(api, "SELECT id FROM medical_institution")) == 2
        assert not api.logs
    assert response.headers["x-request-id"] in str(warning.call_args_list)
    assert "ack-lost" not in str(warning.call_args_list)


@pytest.mark.parametrize("unexpected", [True, False])
async def test_rollback_and_safe_fault(api, unexpected):
    def fail(session):
        session.flush()
        raise (RuntimeError if unexpected else SQLAlchemyError)("private-marker")

    with observe(api) as trace:
        event.listen(Session, "before_commit", fail)
        try:
            response = await api.client.post(MI, headers=api.admin, json=DATA)
        finally:
            event.remove(Session, "before_commit", fail)
    code = "COMMON_INTERNAL_ERROR" if unexpected else "INSTITUTION_UNAVAILABLE"
    body(response, 500 if unexpected else 503, code)
    assert "private-marker" not in response.text
    assert await rows(api, "SELECT id FROM medical_institution") == [{"id": 1}]
    assert trace[-2:] == ["rollback", False]
    failures(
        api, response, 33, [CREATE], code, "服务内部错误" if unexpected else "医疗机构服务暂不可用"
    )


async def test_error_after_commit_not_reclassified(api, monkeypatch):
    monkeypatch.setattr(router, "_result", Mock(side_effect=RuntimeError("private-marker")))
    response = await api.client.post(MI, headers=api.admin, json=DATA)
    body(response, 500, "COMMON_INTERNAL_ERROR")
    assert len(await rows(api, "SELECT id FROM medical_institution")) == 2
    [message] = api.logs
    assert message.success and message.action == CREATE
    assert message.request_id == response.headers["x-request-id"]


async def test_publication_failure_isolated(api, monkeypatch):
    warning = Mock()
    monkeypatch.setattr(logger, "warning", warning)
    submit = Mock(side_effect=OSError("private-marker"))
    api.app.state.operation_publisher.submit = submit
    saved = await api.client.post(MI, headers=api.admin, json=DATA)
    body(saved, 201)
    duplicate = await api.client.post(MI, headers=api.admin, json=DATA)
    body(duplicate, 409, "INSTITUTION_NAME_CONFLICT")
    assert len(await rows(api, "SELECT id FROM medical_institution")) == 2
    assert await rows(api, "SELECT id FROM operation_logs") == [{"id": 1}]
    events = [call.args[0] for call in submit.call_args_list]
    assert [(e.success, e.request_id) for e in events] == [
        (ok, res.headers["x-request-id"]) for ok, res in [(True, saved), (False, duplicate)]
    ]
    for e in events:
        assert e.request_id in str(warning.call_args_list)
    assert "private-marker" not in str(warning.call_args_list)
