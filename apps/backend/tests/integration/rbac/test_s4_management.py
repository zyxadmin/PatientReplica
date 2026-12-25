import asyncio
from unittest.mock import Mock

import pytest
from sqlalchemy import text

from app.main import create_app
from app.modules.operation_logs import publisher
from tests.integration.rbac.management_checks import (
    deliver,
    emitted,
    fail_insert,
    lose_ack,
    observe,
    race,
    snapshot,
)
from tests.integration.rbac.test_access_contract import PREFIX, REQUIRES, VIEW
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body, permissions
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_broker import rabbit as rabbit
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_admin_locking import cancel, check_lock, waiting
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]

D = "/departments"
R = "/roles"
TREE = "/permissions/tree"
GRANT = "/roles/10/permissions"
ODS = "ods.view"
OPS = [
    ("GET", TREE, None),
    ("PUT", R + "/{id}/permissions", {"version": 1, "permission_codes": [VIEW]}),
]
for root in (D, R):
    OPS.extend(
        [
            ("GET", root, None),
            ("POST", root, {"name": "X"} | ({"department_id": "1"} if root == R else {})),
            ("GET", root + "/{id}", None),
            ("PATCH", root + "/{id}", {"version": 1, "name": "X"}),
            ("DELETE", root + "/{id}", None),
        ]
    )


async def test_s4_contract():
    doc = create_app().openapi()
    ids = []
    for method, path, _ in OPS:
        op = doc["paths"][PREFIX + path][method.lower()]
        ids.append(op["operationId"])
        assert op["security"] == [{"AdminSession": []}]
        expected = {"401", "403", "503", {"POST": "201", "DELETE": "204"}.get(method, "200")}
        if "{id}" in path:
            expected.add("404")
        if method != "GET":
            expected.update(["409", "422"])
            assert any(
                p["name"].lower() == "x-csrf-token" and p["required"] for p in op["parameters"]
            )
            if method == "DELETE":
                assert any(
                    p["name"] == "version" and p["in"] == "query" and p["required"]
                    for p in op["parameters"]
                )
            else:
                ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
                model = doc["components"]["schemas"][ref.split("/")[-1]]
                assert model["additionalProperties"] is False
                if method != "POST":
                    assert "version" in model["required"]
        assert expected <= op["responses"].keys()
    assert len(set(ids)) == 12


async def test_s4_guard(api):
    await api.write("INSERT INTO role_permissions VALUES (10,'ods.view')")
    before = await snapshot(api)
    expected = {}
    for method, path, data in OPS:
        for headers, status, code in [
            ({"Origin": api.admin["Origin"]}, 401, "AUTH_UNAUTHORIZED"),
            (api.user, 403, "AUTH_FORBIDDEN"),
            *(
                []
                if method == "GET"
                else [
                    (api.admin | {"Origin": "https://bad.example"}, 403, "AUTH_ORIGIN_FORBIDDEN"),
                    (api.admin | {"X-CSRF-Token": "bad"}, 403, "AUTH_CSRF_INVALID"),
                ]
            ),
        ]:
            for uid in ("1" if path.startswith(D) else "10", "999"):
                url = path.format(id=uid) + ("?version=1" if method == "DELETE" else "")
                result = await api.client.request(method, url, json=data, headers=headers)
                body(result, status, code)
                if method != "GET" and code == "AUTH_FORBIDDEN":
                    root = "departments" if path.startswith(D) else "roles"
                    verb = {
                        "POST": "create",
                        "PATCH": "update",
                        "PUT": "update_permissions",
                        "DELETE": "delete",
                    }[method]
                    expected[result.headers["x-request-id"]] = root + "." + verb
                if "{id}" not in path:
                    break
    assert await snapshot(api) == before
    assert len(api.logs) == len(expected) == 12
    assert {e.request_id: e.action for e in api.logs} == expected
    for item in api.logs:
        assert not item.success and item.operator_id == 11
        assert item.details.model_dump() == {
            "error_code": "AUTH_FORBIDDEN",
            "error_message": "无权访问",
        }


async def test_tree_and_replace(api, rabbit):
    menus = body(await api.client.get(TREE, headers=api.admin))
    op = create_app().openapi()["paths"][PREFIX + TREE]["get"]
    assert menus == op["responses"]["200"]["content"]["application/json"]["example"]["data"]
    assert len(menus) == 2
    assert menus[1]["name"] == "知识库管理"
    added = [leaf for group in menus[1]["children"] for leaf in group["children"]]
    assert len(added) == 6
    assert (menus[0]["key"], menus[0]["name"]) == ("data_center", "数据中心")
    groups = menus[0]["children"]
    assert [(g["key"], g["name"]) for g in groups] == [
        ("medical_institutions", "医疗机构"),
        ("ods", "原始数据管理"),
    ]
    leaves = [leaf for group in groups for leaf in group["children"]]
    assert len(groups) == 2 and all(g["name"] and g["key"] and g["children"] for g in groups)
    assert len({g["key"] for g in groups}) == 2
    by_group = {g["name"]: {leaf["code"] for leaf in g["children"]} for g in groups}
    assert by_group == {
        "医疗机构": {c for c in REQUIRES if c.startswith("medical_institutions.")},
        "原始数据管理": {c for c in REQUIRES if c.startswith("ods.")},
    }
    assert len(leaves) == 9 and all(leaf["name"] for leaf in leaves)
    assert {leaf["code"]: tuple(leaf["requires"]) for leaf in leaves + added} == REQUIRES
    await api.write("INSERT INTO role_permissions VALUES(10,'retired.read')")
    await permissions(api, api.user, [])
    detail = body(await api.client.get(R + "/10", headers=api.admin))
    assert (
        detail["invalid_permission_codes"] == ["retired.read"] and detail["permission_codes"] == []
    )
    for v, codes in enumerate(([VIEW, "medical_institutions.update"], [ODS], []), 1):
        api.calls.clear()
        with observe(api) as timeline:
            response = await api.client.put(
                GRANT, headers=api.admin, json={"version": v, "permission_codes": codes}
            )
        assert body(response)["version"] == v + 1
        events = emitted(api, response, True)
        assert [e.action for e in events] == ["roles.update_permissions"]
        assert events[0].details.id == "10"
        assert timeline[-len(events) - 1 :] == ["commit", *([True] * len(events))]
        await check_lock(api, [33])
        detail = body(await api.client.get(R + "/10", headers=api.admin))
        assert (
            sorted(detail["permission_codes"]) == sorted(codes)
            and detail["invalid_permission_codes"] == []
        )
        assert await rows(
            api, "SELECT permission_code FROM role_permissions WHERE role_id=10 ORDER BY 1"
        ) == [{"permission_code": code} for code in sorted(codes)]
        await permissions(api, api.user, codes)
        selected = set(detail["permission_codes"])
        if selected:
            current, other = (
                ("医疗机构", "原始数据管理") if VIEW in codes else ("原始数据管理", "医疗机构")
            )
            assert selected < by_group[current] and selected.isdisjoint(by_group[other])
        wire = " ".join(e.model_dump_json() for e in events)
        assert all(
            code in wire
            for code in [
                *codes,
                *([["retired.read"], [VIEW, "medical_institutions.update"], [ODS]][v - 1]),
            ]
        )
        if v == 1:
            await deliver(events[0], rabbit)


async def test_invalid_initial_permissions(api):
    before = await snapshot(api)
    for codes in (
        ["ods.upload"],
        [VIEW, "unknown"],
        ["*"],
        ["ods.*"],
        ["data_center"],
        ["medical_institutions"],
        ["ods"],
    ):
        res = await api.client.post(
            R,
            headers=api.admin,
            json={"department_id": "1", "name": "Rejected", "permission_codes": codes},
        )
        assert res.status_code == 422
        if codes == ["ods.upload"]:
            assert ODS in res.text
        assert await snapshot(api) == before


async def test_invalid_sets_and_atomic_failure(api):
    await api.write("INSERT INTO role_permissions VALUES(10,'medical_institutions.view')")
    before = await snapshot(api)
    for codes in (
        [VIEW, "data_center"],
        [VIEW, "medical_institutions"],
        [VIEW, "ods"],
        [VIEW, "*"],
        ["ods.*"],
        ["unknown"],
        ["ods.upload"],
        ["medical_institutions.update"],
        None,
    ):
        response = await api.client.put(
            GRANT, headers=api.admin, json={"version": 1, "permission_codes": codes}
        )
        assert response.status_code == 422
        if codes == ["ods.upload"]:
            assert ODS in response.text
        assert await snapshot(api) == before
    for data in (
        {"version": 1},
        {"permission_codes": []},
        {"version": 1, "permission_codes": [], "status": 0},
    ):
        assert (await api.client.put(GRANT, headers=api.admin, json=data)).status_code == 422
    with observe(api) as trace, fail_insert(api, "role_permissions"):
        result = await api.client.put(
            GRANT, headers=api.admin, json={"version": 1, "permission_codes": [ODS]}
        )
    assert result.status_code == 503
    batch = emitted(api, result, False)
    assert [e.action for e in batch] == ["roles.update_permissions"]
    assert trace[-len(batch) - 1 :] == ["rollback", *([False] * len(batch))]
    assert await snapshot(api) == before


async def test_directory_lifecycle(api):
    async def change(method, path, expected_status=200, **payload):
        api.calls.clear()
        resp = await api.client.request(method, path, headers=api.admin, json=payload or None)
        assert resp.status_code == expected_status
        events = emitted(api, resp, expected_status < 400, "private description")
        action = {"POST": "create", "PATCH": "update", "DELETE": "delete"}[method]
        assert path.split("/")[1] + "." + action in {e.action for e in events}
        await check_lock(api, [33])
        if expected_status == 204:
            assert not resp.content
            return " ".join(e.model_dump_json() for e in events)
        if expected_status < 400:
            return body(resp, expected_status)
        return resp.json()["code"]

    for root in (D, R):
        base = {"department_id": "1"} if root == R else {}
        for bad in (
            {"name": " "},
            {"name": "x" * 101},
            {"name": "X", "description": "x" * 501},
            {"name": "X", "status": 2},
            {"name": "X", "extra": 1},
        ):
            assert (
                await api.client.post(root, headers=api.admin, json=base | bad)
            ).status_code == 422
    department = await change("POST", D, 201, name=" Demo ", description="private description")
    did = department["id"]
    assert did.isdecimal()
    dp = D + "/" + did
    await change("POST", D, 409, name="Demo")
    role = await change("POST", R, 201, department_id=did, name="R1", permission_codes=[ODS])
    rid = role["id"]
    rp = R + "/" + rid
    await change("POST", R, 409, department_id=did, name=" R1 ")
    info = body(await api.client.get(dp, headers=api.admin))
    assert (
        info["name"],
        info["version"],
        info["member_count"],
        info["role_count"],
        info["status"],
    ) == ("Demo", 1, 0, 1, 1)
    assert info["created_at"] and info["updated_at"]
    assert (
        await api.client.patch(rp, headers=api.admin, json={"department_id": "2", "version": 1})
    ).status_code == 422
    assert await change("DELETE", dp + "?version=1", 409) == "DEPARTMENT_IN_USE"
    for path in (dp, rp):
        assert (await api.client.delete(path, headers=api.admin)).status_code == 422
        assert (await change("PATCH", path, name="Updated", description=None, version=1))[
            "version"
        ] == 2
        assert await change("DELETE", path + "?version=1", 409) == "VERSION_CONFLICT"
        updated = body(await api.client.get(path, headers=api.admin))
        assert updated["name"] == "Updated" and updated["description"] is None
    inactive = await change("POST", R, 201, department_id=did, name="Inactive", status=0)
    for status, expected in [(0, inactive["id"]), (1, rid)]:
        page = body(
            await api.client.get(
                R, params={"department_id": did, "status": status}, headers=api.admin
            )
        )
        assert page["total"] == 1 and [r["id"] for r in page["items"]] == [expected]
        assert page["items"][0]["status"] == status
    await change("DELETE", R + "/" + inactive["id"] + "?version=1", 204)
    page = body(await api.client.get(D, params={"page_size": 1}, headers=api.admin))
    assert page["total"] == 3 and len(page["items"]) == 1
    wire = await change("DELETE", rp + "?version=2", 204)
    assert "Updated" in wire and ODS in wire
    assert not await rows(api, "SELECT * FROM role_permissions WHERE role_id=:rid", rid=rid)
    assert "Updated" in await change("DELETE", dp + "?version=2", 204)
    for path in (dp, rp):
        assert (await api.client.delete(path + "?version=2", headers=api.admin)).status_code == 404


async def test_disable_restore_and_occupancy(api):
    await api.write(
        "INSERT INTO role_permissions VALUES(10,'ods.view')",
        "INSERT INTO user_departments VALUES(44,1)",
    )
    saved = (await snapshot(api))[3:6]
    await permissions(api, api.user, [ODS])
    for path, status, v, expected in [
        (R + "/10", 0, 1, []),
        (D + "/1", 0, 1, []),
        (R + "/10", 1, 2, []),
        (D + "/1", 1, 2, [ODS]),
    ]:
        res = await api.client.patch(path, headers=api.admin, json={"version": v, "status": status})
        assert body(res)["version"] == v + 1
        batch = emitted(api, res, True)
        action = "enable" if status else "disable"
        assert [e.action for e in batch] == [path.split("/")[1] + "." + action]
        await permissions(api, api.user, expected)
        assert (await snapshot(api))[3:6] == saved
        if not status:
            deletion = await api.client.delete(path + "?version=2", headers=api.admin)
            body(deletion, 409, "ROLE_IN_USE" if path.startswith(R) else "DEPARTMENT_IN_USE")
            emitted(api, deletion, False)
    await api.write(
        "DELETE FROM user_roles WHERE department_id=1",
        "DELETE FROM roles WHERE department_id=1",
        "DELETE FROM user_departments WHERE user_id=11 AND department_id=1",
    )
    body(await api.client.delete(D + "/1?version=3", headers=api.admin), 409, "DEPARTMENT_IN_USE")


async def test_role_shared_version(api):
    a, b = await race(
        api,
        lambda: api.client.patch(
            R + "/10", headers=api.admin, json={"name": "Winner", "version": 1}
        ),
        lambda: api.client.put(
            GRANT, headers=api.admin, json={"version": 1, "permission_codes": [VIEW]}
        ),
    )
    assert body(a)["version"] == 2
    body(b, 409, "VERSION_CONFLICT")
    emitted(api, a, True)
    assert [e.action for e in emitted(api, b, False)] == ["roles.update_permissions"]
    assert await rows(api, "SELECT name,version FROM roles WHERE id=10") == [
        {"name": "Winner", "version": 2}
    ]
    await permissions(api, api.user, [])


async def test_s4_unknown_commit(api, monkeypatch):
    with lose_ack(api, monkeypatch) as warning:
        res = await api.client.patch(
            D + "/1", headers=api.admin, json={"version": 1, "name": "Saved"}
        )
        assert res.status_code == 503
    assert res.headers["x-request-id"] in str(warning.call_args_list)
    assert await rows(api, "SELECT name FROM departments WHERE id=1") == [{"name": "Saved"}]


async def test_s4_waiting_operator_demoted(api):
    await api.write("UPDATE admin_users SET is_admin=1 WHERE id=11")
    async with api.db.begin() as db:
        await db.execute(text("UPDATE admin_users SET is_admin=0 WHERE id=33"))
        task = asyncio.create_task(
            api.client.put(
                GRANT, headers=api.admin, json={"version": 1, "permission_codes": [VIEW]}
            )
        )
        try:
            await waiting(api, task)
        except BaseException:
            await cancel(task)
            raise
    result = await asyncio.wait_for(task, 10)
    body(result, 403, "AUTH_FORBIDDEN")
    assert [e.action for e in emitted(api, result, False)] == ["roles.update_permissions"]
    assert not await rows(api, "SELECT * FROM role_permissions")
    assert not any(e.success for e in api.logs)


async def test_s4_offline_and_default_role(api, monkeypatch):
    warning = Mock()
    monkeypatch.setattr(publisher.logger, "warning", warning)
    api.app.state.operation_publisher = publisher.Publisher()
    data = {"department_id": "1", "name": "Default"}
    res = await api.client.post(R, headers=api.admin, json=data)
    rid = body(res, 201)["id"]
    detail = body(await api.client.get(R + "/" + rid, headers=api.admin))
    assert detail["permission_codes"] == [] and detail["status"] == 1
    conflict = await api.client.post(R, headers=api.admin, json=data)
    assert conflict.status_code == 409
    for response in (res, conflict):
        assert response.headers["x-request-id"] in str(warning.call_args_list)
    assert not await rows(api, "SELECT id FROM operation_logs WHERE id<>1")
