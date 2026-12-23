import json
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_sessions import USER_ID, check, login, update
from test_sessions import env as env
from test_sessions import keys as keys
from test_sessions import migrated as migrated
from test_sessions import migration_dir as migration_dir

from app.modules.operation_logs.publisher import Publisher

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
BASE = "/api/v1/operation-logs"
DEFS = BASE + "/definitions"
DETAIL = BASE + "/3"


async def get(c, path=BASE, **params):
    r = await c.get(path, params=params)
    check(r, 200)
    return r.json()["data"]


async def test_history(env, monkeypatch):
    c = env.c
    for url in [BASE, DEFS, DETAIL]:
        check(await c.get(url), 401)
    await login(c)
    seen = []
    monkeypatch.setattr(Publisher, "submit", lambda self, item: seen.append(item))
    details = {"id": "456", "username": "target", "real_name": "示例"}
    async with env.engine.begin() as db:
        for n in range(1, 6):
            await db.execute(
                text("""INSERT INTO operation_logs
                (id,event_id,operator_id,operator_name,action,success,details,request_id,created_at)
                VALUES (:id,:eid,:op,'原姓名',:action,1,:details,:rid,:created)"""),
                dict(
                    id=n,
                    eid=str(uuid4()),
                    op=int(USER_ID) if n in (1, 4) else 55,
                    action="admin_users.create" if n == 3 else "auth.login",
                    details=json.dumps(details) if n == 3 else None,
                    rid=uuid4().hex,
                    created=f"2026-11-01 00:00:0{5 if n == 3 else min(n, 4)}.000001",
                ),
            )
        await db.execute(text("UPDATE operation_logs SET ip_address='2001:db8::3' WHERE id=3"))
    await update(env, "UPDATE admin_users SET real_name='后来姓名'")
    actions = await get(c, DEFS)
    assert {x["action"] for x in actions} == {
        "departments.create",
        "departments.update",
        "departments.enable",
        "departments.disable",
        "departments.delete",
        "roles.create",
        "roles.update",
        "roles.enable",
        "roles.disable",
        "roles.delete",
        "roles.update_permissions",
        "admin_users.update_memberships",
        "auth.login",
        "auth.logout",
        "admin_users.create",
        "admin_users.update",
        "admin_users.enable",
        "admin_users.disable",
        "admin_users.grant_admin",
        "admin_users.revoke_admin",
        "admin_users.change_own_password",
        "medical_institutions.create",
        "medical_institutions.update",
        "medical_institutions.enable",
        "medical_institutions.disable",
        "ods.create_import_batch",
        "ods.rescan_file",
        "ods.retry_failed_rows",
        "ods.void_file",
        "ods.void_import_batch",
    }
    assert all(x["module_name"] and x["name"] for x in actions)
    first = await get(c, page_size=2)
    assert first["total"] == 5 and [x["id"] for x in first["items"]] == ["3", "5"]
    second = await get(c, page=2, page_size=2)
    assert [r["id"] for r in second["items"]] == ["4", "2"]
    old = second["items"][0]
    assert old["operator_name"] == "原姓名" and old["operator_id"] == USER_ID
    assert old["ip_address"] is None
    assert old["created_at"] == "2026-11-01T00:00:04.000001Z"
    for item in [first["items"][0], await get(c, DETAIL)]:
        assert item["ip_address"] == "2001:db8::3"
        assert item["action"] == "admin_users.create" and item["success"] is True
        assert item["module"] == "admin_users" and item["operator_id"] == "55"
    assert "details" not in first["items"][0]
    page = await get(c, page=10, page_size=2)
    assert page["items"] == [] and page["total"] == 5
    q = dict(
        operator_id="55",
        module="auth",
        action="auth.login",
        success="true",
        created_at_start="2026-11-01T08:00:02.000001+08:00",
        created_at_end="2026-11-01T00:00:04.000001Z",
    )
    since = await get(c, created_at_start=q["created_at_start"])
    assert since["total"] == 4 and [r["id"] for r in since["items"]] == ["3", "5", "4", "2"]
    until = await get(c, created_at_end=q["created_at_end"])
    assert until["total"] == 2 and [r["id"] for r in until["items"]] == ["2", "1"]
    filtered = await get(c, **q)
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == "2"
    assert (await get(c, success="false"))["total"] == 0
    assert (await get(c, module="admin_users"))["total"] == 1
    assert (await get(c, operator_id=USER_ID))["total"] == 2
    assert (await get(c, action="auth.login"))["total"] == 4
    assert (await get(c, DETAIL))["details"] == details
    assert (await get(c, DETAIL)).get("institution") is None
    assert (await get(c, BASE + "/1"))["details"] is None
    check(await c.get(BASE + "/99"), 404)
    for params in (
        {"page": 0},
        {"operator_id": "-1"},
        {"action": "invalid"},
        {"module": "bad"},
        {"created_at_start": "2026-12-01"},
        {"created_at_end": "2026-01-01T00:00:00"},
        {"created_at_start": "2026-01-01T00:00:00Z", "created_at_end": "2025-01-01T00:00:00Z"},
    ):
        check(await c.get(BASE, params=params), 422)
    for method in ("POST", "DELETE", "PATCH"):
        assert (await c.request(method, DETAIL)).status_code == 405
    await update(env, "UPDATE admin_users SET status=0")
    for url in (BASE, DEFS, DETAIL):
        check(await c.get(url), 401)
    assert not seen
