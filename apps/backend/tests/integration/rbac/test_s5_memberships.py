import pytest

from app.main import create_app
from tests.integration.rbac.management_checks import (
    deliver,
    emitted,
    fail_insert,
    lose_ack,
    observe,
    race,
    snapshot,
)
from tests.integration.rbac.test_access_contract import MI, PREFIX, REQUIRES, VIEW
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body, permissions
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_broker import rabbit as rabbit
from tests.integration.rbac.test_admin_changes import (
    CREATE,
    EDIT,
    GRANT,
    REVOKE,
    UPDATE,
    USERS,
    registration,
    rows,
)
from tests.integration.rbac.test_admin_locking import check_lock
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]

MEMBER = "admin_users.update_memberships"
TARGET = USERS + "/22"


def failed(api, response, *actions):
    batch = emitted(api, response, False)
    assert sorted(e.action for e in batch) == sorted(actions)
    return batch


def department_roles(detail):
    groups = detail["memberships"]
    assert len(groups) == len({m["department_id"] for m in groups})
    return {m["department_id"]: sorted(r["id"] for r in m["roles"]) for m in groups}


def member(dept, *roles):
    return {"department_id": str(dept), "role_ids": list(map(str, roles))}


async def save(api, uid, version, items, **fields):
    return await api.client.patch(
        f"{USERS}/{uid}",
        headers=api.admin,
        json={"version": version, "memberships": items, **fields},
    )


async def linked(api, uid):
    result = await rows(
        api,
        """SELECT d.department_id,r.role_id FROM user_departments d
    LEFT JOIN user_roles r USING(user_id,department_id)
    WHERE d.user_id=:uid ORDER BY 1,2""",
        uid=uid,
    )
    return [(r["department_id"], r["role_id"]) for r in result]


async def test_s5_contract():
    doc = create_app().openapi()
    paths = doc["paths"]
    schemas = doc["components"]["schemas"]
    for key in ("Registration", "AdminEdit"):
        model = schemas[key]
        assert "memberships" in model["properties"] and "memberships" not in model["required"]
        array = model["properties"]["memberships"]
        assert array["type"] == "array"
        item = schemas[array["items"]["$ref"].split("/")[-1]]
        assert set(item["required"]) == {"department_id", "role_ids"}
        assert item["additionalProperties"] is False
    assert {"department_id", "role_id", "is_admin"} <= {
        p["name"] for p in paths[PREFIX + USERS]["get"]["parameters"] if p["in"] == "query"
    }
    assert "departments" in schemas["AdminRow"]["properties"]
    assert "memberships" in schemas["AdminDetail"]["properties"]


async def test_http_create_assign_demote_leave_rejoin(api, rabbit):
    async def create(path, **fields):
        return body(await api.client.post(path, headers=api.admin, json=fields), 201)["id"]

    did = await create("/departments", name="New Dept")
    rid = await create("/roles", name="New Role", department_id=did, permission_codes=[VIEW])
    data = registration()
    api.calls.clear()
    with observe(api) as trace:
        response = await api.client.post(
            USERS,
            headers=api.admin,
            json=data
            | {"memberships": [member(did, rid), member(1, 10, 11), member(2)], "is_admin": True},
        )
    new = body(response, 201)
    uid = new["id"]
    batch = emitted(
        api,
        response,
        True,
        new["initial_password"],
        data["phone"],
        data["email"],
        data["captcha_code"],
        data["captcha_id"],
    )
    assert {e.action for e in batch} == {CREATE, GRANT, MEMBER} and len(batch) == 3
    assert trace[-4:] == ["commit", True, True, True]
    await check_lock(api, [33, int(uid)])
    [message] = [e for e in batch if e.action == MEMBER]
    assert message.details.id == uid
    await deliver(message, rabbit)
    assert await linked(api, uid) == [(1, 10), (1, 11), (2, None), (int(did), int(rid))]
    [account] = await rows(api, "SELECT password_version FROM admin_users WHERE id=:uid", uid=uid)
    token = api.headers(int(uid), account["password_version"])
    await permissions(api, token, REQUIRES, admin=True)
    response = await save(
        api, uid, 1, [member(did, rid), member(2, 20)], is_admin=False, real_name="Edited"
    )
    assert body(response)["version"] == 2
    batch = emitted(api, response, True)
    assert sorted(e.action for e in batch) == sorted([UPDATE, REVOKE, MEMBER])
    assert await linked(api, uid) == [(2, 20), (int(did), int(rid))]
    detail = body(await api.client.get(f"{USERS}/{uid}", headers=api.admin))
    assert (
        detail["real_name"] == "Edited" and detail["is_admin"] is False and detail["version"] == 2
    )
    assert department_roles(detail) == {"2": ["20"], did: [rid]}
    await permissions(api, token, [VIEW])
    body(await api.client.get(MI, headers=token))
    body(await api.client.get(USERS, headers=token), 403, "AUTH_FORBIDDEN")
    before = await snapshot(api)
    stale = await save(api, uid, 1, [])
    body(stale, 409, "VERSION_CONFLICT")
    failed(api, stale, MEMBER)
    assert await snapshot(api) == before
    for version, items, expected in [
        (2, [member(2, 20)], [(2, 20)]),
        (3, [member(2, 20), member(did)], [(2, 20), (int(did), None)]),
        (4, [], []),
    ]:
        res = await save(api, uid, version, items)
        assert body(res)["version"] == version + 1
        assert [e.action for e in emitted(api, res, True)] == [MEMBER]
        assert await linked(api, uid) == expected
        await permissions(api, token, [])
        body(await api.client.get(MI, headers=token), 403, "AUTH_FORBIDDEN")


async def test_preserve_or_remove_disabled(api):
    await api.write(
        "UPDATE departments SET status=0 WHERE id=1",
        "UPDATE roles SET status=0 WHERE id=20",
        "INSERT INTO role_permissions VALUES(10,'ods.view'),(20,'ods.view')",
    )
    detail = body(await api.client.get(EDIT, headers=api.admin))
    groups = detail["memberships"]
    assert department_roles(detail) == {"1": ["10", "11"], "2": ["20"]}
    assert {m["department_id"]: (m["department_name"], m["status"]) for m in groups} == {
        "1": ("D1", 0),
        "2": ("D2", 1),
    }
    assert {r["id"]: (r["name"], r["status"]) for m in groups for r in m["roles"]} == {
        "10": ("R1", 1),
        "11": ("R2", 1),
        "20": ("R1", 0),
    }
    await permissions(api, api.user, [])
    changed = await api.client.patch(
        EDIT, headers=api.admin, json={"version": 1, "real_name": "Retained"}
    )
    assert body(changed)["version"] == 2
    assert await linked(api, 11) == [(1, 10), (1, 11), (2, 20)]
    assert (
        body(await save(api, 11, 2, [member(1, 10), member(2, 20)], real_name="Keep"))["version"]
        == 3
    )
    assert await linked(api, 11) == [(1, 10), (2, 20)]
    before = await snapshot(api)
    for uid, v, items in [
        (11, 3, [member(1, 10, 11)]),
        (22, 1, [member(1)]),
        (22, 1, [member(2, 20)]),
    ]:
        rejected = await save(api, uid, v, items)
        assert rejected.status_code == 422
        failed(api, rejected, MEMBER)
        assert await snapshot(api) == before
    body(await save(api, 11, 3, []))
    await api.write("UPDATE departments SET status=1", "UPDATE roles SET status=1")
    assert not await linked(api, 11)
    await permissions(api, api.user, [])


async def test_reject_invalid_relations(api):
    # Start with a valid assignment so blanket rejection cannot pass.
    body(await save(api, 22, 1, [member(1)]))
    before = await snapshot(api)
    for invalid in [
        None,
        [member(1), member(1, 10)],
        [member(2, 20, 20)],
        [member(1) | {"extra": 1}],
    ]:
        response = await save(api, 22, 2, invalid, is_admin=True)
        assert response.status_code == 422
        assert await snapshot(api) == before
    for invalid in ([member(1, 20)], [member(99)], [member(1, 999)]):
        response = await save(api, 22, 2, invalid, is_admin=True)
        assert response.status_code == 422
        failed(api, response, GRANT, MEMBER)
        assert await snapshot(api) == before
    data = registration()
    response = await api.client.post(
        USERS, headers=api.admin, json=data | {"memberships": [member(1, 20)]}
    )
    assert response.status_code == 422
    emitted(api, response, False, data["phone"], data["captcha_code"])
    failed(api, response, CREATE, MEMBER)
    assert await snapshot(api) == before
    body(
        await api.client.patch(TARGET, headers=api.user, json={"version": 2, "memberships": []}),
        403,
        "AUTH_FORBIDDEN",
    )


@pytest.mark.parametrize("create", [True, False])
async def test_late_rollback(api, create):
    before = await snapshot(api)
    data = registration()
    items = [member(1, 10), member(2, 20)]
    with observe(api) as trace, fail_insert(api, "user_roles"):
        if create:
            result = await api.client.post(
                USERS, headers=api.admin, json=data | {"memberships": items, "is_admin": True}
            )
        else:
            result = await save(
                api, 22, 1, items, is_admin=True, real_name="Rollback", phone=data["phone"]
            )
        assert result.status_code == 503
    batch = emitted(
        api, result, False, data["phone"], data["email"], data["captcha_code"], "Rollback"
    )
    assert sorted(e.action for e in batch) == sorted([CREATE if create else UPDATE, GRANT, MEMBER])
    assert trace[-len(batch) - 1 :] == ["rollback", *([False] * len(batch))]
    assert await snapshot(api) == before


async def test_member_filters_and_page_cost(api):
    await api.write(
        "INSERT INTO user_departments VALUES(33,1),(44,1)",
        "INSERT INTO user_roles VALUES(33,1,10),(44,1,11)",
    )

    async def page(**params):
        api.calls.clear()
        data = body(await api.client.get(USERS, headers=api.admin, params=params))
        reads = sum(q.strip().lower().startswith("select") for q, _ in api.calls)
        assert all(
            {"departments", "version", "is_admin", "status", "id", "real_name"} <= row.keys()
            for row in data["items"]
        )
        return data, reads

    for query, ids in [
        ({"role_id": "10"}, {"11", "33"}),
        ({"department_id": "1", "role_id": "20"}, set()),
        ({"department_id": "2", "role_id": "20"}, {"11"}),
        ({"department_id": "2"}, {"11", "22"}),
        ({"is_admin": "true"}, {"33"}),
        ({"is_admin": "false", "department_id": "1"}, {"11", "44"}),
    ]:
        data, _ = await page(**query)
        assert data["total"] == len(ids) == len(data["items"])
        assert {item["id"] for item in data["items"]} == ids
    small, n = await page(department_id="1", page_size=1)
    full, m = await page(department_id="1", page_size=3)
    assert small["total"] == full["total"] == 3 and n == m and n > 0
    assert len(small["items"]) == 1 and len(full["items"]) == 3
    assert {i["id"] for i in full["items"]} == {"11", "33", "44"}
    [row] = [i for i in full["items"] if i["id"] == "11"]
    assert {d["id"]: d["name"] for d in row["departments"]} == {"1": "D1", "2": "D2"}
    second, _ = await page(department_id="1", page_size=1, page=2)
    assert [*small["items"], *second["items"]] == full["items"][:2]


@pytest.mark.parametrize("mode", ["delete", "disable", "assign"])
async def test_assignment_race(api, mode):
    await api.write(
        "DELETE FROM user_roles WHERE role_id=10",
        "INSERT INTO role_permissions VALUES(10,'medical_institutions.view')",
    )

    def assign():
        return save(api, 22, 1, [member(1, 10)])

    def remove():
        if mode == "disable":
            return api.client.patch(
                "/roles/10", headers=api.admin, json={"version": 1, "status": 0}
            )
        return api.client.delete("/roles/10?version=1", headers=api.admin)

    first, last = (
        await race(api, assign, remove) if mode == "assign" else await race(api, remove, assign)
    )
    emitted(api, first, True)
    failed(api, last, "roles.delete" if mode == "assign" else MEMBER)
    if mode == "assign":
        body(first)
        body(last, 409, "ROLE_IN_USE")
        assert await linked(api, 22) == [(1, 10)]
        await permissions(api, api.empty, [VIEW])
    else:
        assert first.status_code == (204 if mode == "delete" else 200)
        assert last.status_code == 422
        assert await linked(api, 22) == [(2, None)]
        assert await rows(api, "SELECT status FROM roles WHERE id=10") == (
            [] if mode == "delete" else [{"status": 0}]
        )
        await permissions(api, api.empty, [])


async def test_s5_unknown_commit(api, monkeypatch):
    with lose_ack(api, monkeypatch) as warning:
        res = await save(api, 22, 1, [member(1, 10)])
        assert res.status_code == 503
    assert res.headers["x-request-id"] in str(warning.call_args_list)
    assert await linked(api, 22) == [(1, 10)]
