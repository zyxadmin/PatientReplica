"""S1. Disposable MySQL only. The API fixture signs sessions, no network broker."""

import asyncio
import json

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from tests.integration.rbac.management_checks import fail_insert, observe
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body, grant, permissions
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_failure_history import consume
from tests.integration.rbac.test_rbac_migration import (
    INI,
    account,
    seed_roles,
    sql,
    upgrade,
)
from tests.integration.rbac.test_rbac_migration import isolated as isolated
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = marks
OLD = "20261222_02"
SOURCE = "literature_source"
DISEASE = "literature_disease"
SHARED = {"id", "version", "updated_by", "created_at", "updated_at", "enabled"}
PATH = "/literature-diseases"
SEARCH = "literature.search"
MANAGE = "literature.manage_diseases"
SAMPLE = {
    "name_zh": "示例疾病",
    "name_en": "Sample disease",
    "aliases": {"zh": ["示例简称"], "en": ["Demo alias"]},
    "keywords": ["synthetic marker", "Test term"],
    "enabled": True,
}


def authorization_snapshot(config):
    return {
        table: sorted(sql(config, f"SELECT * FROM {table}"))
        for table in (
            "admin_users",
            "departments",
            "roles",
            "user_departments",
            "user_roles",
            "role_permissions",
        )
    }


@pytest.mark.parametrize("existing", [False, True])
def test_schema_upgrade_and_repeat(isolated, existing):
    if existing:
        upgrade(OLD)
        sql(isolated, account(11), account(22), "UPDATE admin_users SET is_admin=1 WHERE id=22")
        seed_roles(isolated)
        # User 11 is a non-admin. The permission must survive both membership paths.
        grants = authorization_snapshot(isolated)
        assert all(grants.values())
        assert sql(
            isolated,
            """SELECT r.id, p.permission_code
            FROM admin_users a JOIN user_departments ud ON ud.user_id=a.id
            JOIN departments d ON d.id=ud.department_id
            JOIN user_roles ur ON ur.user_id=a.id AND ur.department_id=d.id
            JOIN roles r ON ur.role_id=r.id AND r.department_id=d.id
            JOIN role_permissions p ON p.role_id=r.id
            WHERE a.id=11 AND a.is_admin=0 AND a.status=1 AND r.status=1 AND d.status=1
            ORDER BY r.id""",
        ) == [(10, "ods.view"), (20, "ods.view")]
        before = set(sql(isolated, "SHOW TABLES"))
    upgrade()
    tables = set(sql(isolated, "SHOW TABLES"))
    assert {(SOURCE,), (DISEASE,)} <= tables
    if existing:
        assert tables == before | {(SOURCE,), (DISEASE,)}
        assert authorization_snapshot(isolated) == grants
        assert sql(isolated, "SELECT id,is_admin FROM admin_users ORDER BY id") == [
            (11, 0),
            (22, 1),
        ]
        assert sql(isolated, "SELECT * FROM role_permissions ORDER BY role_id") == [
            (10, "ods.view"),
            (20, "ods.view"),
        ]
    for table, fields, unique, json_fields in [
        (SOURCE, {"source_type", "config"}, "source_type", {"config"}),
        (
            DISEASE,
            {"name_zh", "name_en", "aliases", "keywords"},
            "name_zh",
            {"aliases", "keywords"},
        ),
    ]:
        columns = {row[0]: row for row in sql(isolated, f"SHOW COLUMNS FROM {table}")}
        assert set(columns) == SHARED | fields
        assert columns["id"][1].startswith("bigint")
        assert columns["updated_by"][1].startswith("bigint") and columns["updated_by"][2] == "YES"
        for key in ("created_at", "updated_at"):
            assert columns[key][1:3] == ("datetime(6)", "NO")
        assert columns["version"][1].startswith("int") and columns["version"][2] == "NO"
        assert columns["enabled"][1:3] == ("tinyint(1)", "NO")
        assert columns[unique][1] == ("varchar(32)" if table == SOURCE else "varchar(100)")
        if table == DISEASE:
            assert columns["name_en"][1:3] == ("varchar(255)", "YES")
        assert all(columns[field][2] == "NO" for field in json_fields)
        assert columns["id"][3] == "PRI" and "auto_increment" in columns["id"][5]
        assert columns[unique][2:4] == ("NO", "UNI")
        assert {name for name, col in columns.items() if col[1] == "json"} == json_fields
        assert not sql(
            isolated, f"SELECT id FROM {table} WHERE version<>1 OR updated_by IS NOT NULL"
        )
        with pytest.raises(IntegrityError) as duplicate:
            names = ",".join(sorted(set(columns) - {"id"}))
            sql(isolated, f"INSERT INTO {table} ({names}) SELECT {names} FROM {table} LIMIT 1")
        assert duplicate.value.orig.args[0] == 1062
    [(kind, enabled, raw)] = sql(
        isolated, "SELECT source_type,enabled,config FROM literature_source"
    )
    assert (kind, enabled) == ("europe_pmc", 0)
    cfg = json.loads(raw)
    assert set(cfg) == {
        "website",
        "api_base_url",
        "name",
        "timeout_seconds",
        "requests_per_second",
        "remark",
    }
    assert cfg["api_base_url"].rstrip("/") == "https://www.ebi.ac.uk/europepmc/webservices/rest"
    assert cfg["website"].rstrip("/") == "https://europepmc.org"
    assert cfg["name"] == "Europe PMC" and 3 <= cfg["timeout_seconds"] <= 20
    assert cfg["requests_per_second"] == 1
    query = "SELECT name_zh, keywords, aliases FROM literature_disease WHERE enabled=1"
    seeds = sql(isolated, query)
    assert {name: set(json.loads(words)) for name, words, _ in seeds} == {
        "慢性阻塞性肺疾病": {"chronic obstructive pulmonary disease", "COPD"},
        "心力衰竭": {"heart failure"},
        "冠心病": {"coronary heart disease", "coronary artery disease"},
    }
    aliases = {name: json.loads(value) for name, _, value in seeds}
    assert "慢阻肺" in aliases["慢性阻塞性肺疾病"]["zh"]
    assert "COPD" in aliases["慢性阻塞性肺疾病"]["en"]
    assert "心衰" in aliases["心力衰竭"]["zh"]
    assert dict(sql(isolated, "SELECT name_zh,name_en FROM literature_disease")) == {
        "慢性阻塞性肺疾病": "Chronic Obstructive Pulmonary Disease",
        "心力衰竭": "Heart Failure",
        "冠心病": "Coronary Heart Disease",
    }
    sql(isolated, "UPDATE literature_source SET version=2")
    upgrade()
    assert sql(isolated, "SELECT version FROM literature_source") == [(2,)]
    assert sql(isolated, "SELECT COUNT(*) FROM literature_disease") == [(3,)]
    config = Config(INI)
    command.check(config)
    # Never discard administrator changes, even on an explicit downgrade.
    snapshot = sql(isolated, "SELECT * FROM literature_source")
    sql(
        isolated,
        "UPDATE literature_disease SET version=2, name_zh='示例改名' WHERE name_zh='冠心病'",
    )
    diseases = sql(isolated, "SELECT * FROM literature_disease ORDER BY id")
    with pytest.raises(RuntimeError, match=r"(?i)literature"):
        command.downgrade(config, OLD)
    assert sql(isolated, "SELECT * FROM literature_source") == snapshot
    assert sql(isolated, "SELECT * FROM literature_disease ORDER BY id") == diseases
    assert sql(isolated, "SELECT version_num FROM alembic_version") == [("20261224_01",)]


async def inventory(api):
    return await rows(api, "SELECT * FROM literature_disease ORDER BY id")


def no_success(api, response):
    assert response.json()["request_id"] == response.headers["x-request-id"]
    assert not any(e.success and e.request_id == response.headers["x-request-id"] for e in api.logs)


@pytest.mark.asyncio
async def test_gate_and_role_roundtrip(api):
    assert (await api.client.get(PATH)).status_code == 401
    before = await inventory(api)
    await grant(api, 10, SEARCH)
    body(await api.client.get(PATH, headers=api.user), 403, "AUTH_FORBIDDEN")
    await grant(api, 11, MANAGE)
    await permissions(api, api.user, [SEARCH])
    for verb, path, payload in [
        ("GET", PATH, None),
        ("POST", PATH, SAMPLE),
        ("PATCH", PATH + "/1", {"version": 1, "enabled": False}),
    ]:
        for actor in (api.empty, api.user):
            response = await api.client.request(verb, path, headers=actor, json=payload)
            body(response, 403, "AUTH_FORBIDDEN")
            no_success(api, response)
    codes = [SEARCH, MANAGE, "ods.view"]
    result = await api.client.put(
        "/roles/10/permissions", headers=api.admin, json={"version": 1, "permission_codes": codes}
    )
    assert body(result)["version"] == 2
    await permissions(api, api.user, codes)
    assert body(await api.client.get(PATH, headers=api.user))["total"] == 3
    for forbidden in [{"X-CSRF-Token": "bad"}, {"Origin": "https://untrusted.example"}]:
        response = await api.client.post(PATH, headers=api.user | forbidden, json=SAMPLE)
        assert response.status_code == 403
        no_success(api, response)
        response = await api.client.patch(
            PATH + "/" + str(before[0]["id"]),
            headers=api.user | forbidden,
            json={"version": 1, "enabled": False},
        )
        assert response.status_code == 403
        no_success(api, response)
    for bad in (
        {"keywords": []},
        {"keywords": [f"term {n}" for n in range(21)]},
        {"keywords": ["x" * 81]},
        {"keywords": ["demo@example.test"]},
        {"name_zh": " "},
        {"updated_by": "33"},
    ):
        response = await api.client.post(PATH, headers=api.user, json=SAMPLE | bad)
        assert response.status_code == 422
        assert "demo@example.test" not in response.text
        no_success(api, response)
    assert await inventory(api) == before


@pytest.mark.asyncio
async def test_create_conflict_disable_and_audit(api):
    await grant(api, 10, SEARCH, MANAGE)
    with observe(api) as trace:
        response = await api.client.post(PATH, headers=api.user, json=SAMPLE)
    created = body(response, 201)
    assert trace[-2:] == ["commit", True]
    assert isinstance(created["id"], str) and created["version"] == 1
    assert all(created[key] == value for key, value in SAMPLE.items())
    [event] = [e for e in api.logs if e.request_id == response.headers["x-request-id"]]
    assert event.success and event.operator_id == 11
    assert event.action == "literature_diseases.create"
    wire = event.model_dump_json()
    assert "synthetic marker" not in wire and api.user["X-CSRF-Token"] not in wire
    assert event.details is not None and str(event.details.id) == created["id"]
    await consume((False, json.loads(wire)))
    [audit] = await rows(
        api, "SELECT id FROM operation_logs WHERE request_id=:rid", rid=event.request_id
    )
    log = await api.client.get(f"/operation-logs/{audit['id']}", headers=api.admin)
    assert event.action in log.text and "synthetic marker" not in log.text
    body(log)
    duplicate = await api.client.post(
        PATH, headers=api.admin, json=SAMPLE | {"name_zh": "　示例疾病 "}
    )
    assert duplicate.status_code == 409
    no_success(api, duplicate)
    path = PATH + "/" + created["id"]
    assert (
        await api.client.patch(path, headers=api.admin, json={"enabled": False})
    ).status_code == 422
    changed = body(
        await api.client.patch(path, headers=api.admin, json={"enabled": False, "version": 1})
    )
    assert changed["enabled"] is False and changed["version"] == 2
    assert changed["keywords"] == SAMPLE["keywords"]
    page = body(await api.client.get(PATH, headers=api.user))
    assert page["total"] == 4
    [saved] = [row for row in page["items"] if row["id"] == created["id"]]
    assert saved["enabled"] is False
    assert (
        body(await api.client.patch(path, headers=api.user, json={"enabled": True, "version": 2}))[
            "version"
        ]
        == 3
    )
    [state] = await rows(
        api, "SELECT enabled,updated_by FROM literature_disease WHERE id=:id", id=int(created["id"])
    )
    assert state == {"enabled": 1, "updated_by": 11}
    before = await inventory(api)
    denied = await api.client.patch(
        path, headers=api.user, json={"version": 3, "keywords": ["demo@example.test"]}
    )
    assert denied.status_code == 422 and "demo@example.test" not in denied.text
    no_success(api, denied)
    assert all("demo@example.test" not in e.model_dump_json() for e in api.logs)
    assert await inventory(api) == before
    aliases = {"zh": ["新简称"], "en": ["New alias"]}
    updated = body(
        await api.client.patch(
            path,
            headers=api.user,
            json={
                "version": 3,
                "aliases": aliases,
                "keywords": ["  Example   term ", "example term"],
            },
        )
    )
    assert updated["keywords"] == ["Example term"] and updated["version"] == 4
    assert updated["aliases"] == aliases
    [persisted] = await rows(
        api,
        "SELECT keywords,aliases,version FROM literature_disease WHERE id=:id",
        id=int(created["id"]),
    )
    assert json.loads(persisted["keywords"]) == ["Example term"]
    assert json.loads(persisted["aliases"]) == aliases and persisted["version"] == 4
    reread = body(await api.client.get(PATH, headers=api.user))
    [saved] = [row for row in reread["items"] if row["id"] == created["id"]]
    assert saved["keywords"] == ["Example term"] and saved["aliases"] == aliases
    events = [e for e in api.logs if e.success]
    assert [(e.action, e.operator_id) for e in events] == [
        ("literature_diseases.create", 11),
        ("literature_diseases.disable", 33),
        ("literature_diseases.enable", 11),
        ("literature_diseases.update", 11),
    ]
    private_terms = ("synthetic marker", "test term", "example term")
    for item in events:
        assert str(item.details.id) == created["id"]
        wire = item.model_dump_json().lower()
        assert not any(term in wire for term in private_terms)
    # Read earlier transitions after later edits, so current state cannot stand in for history.
    await consume(*[(False, item.model_dump(mode="json")) for item in events[1:]])
    for item, old, new, changed_words in [
        (events[1], True, False, False),
        (events[2], False, True, False),
        (events[3], True, True, True),
    ]:
        [audit] = await rows(
            api, "SELECT id,details FROM operation_logs WHERE request_id=:rid", rid=item.request_id
        )
        detail = body(await api.client.get(f"/operation-logs/{audit['id']}", headers=api.admin))
        assert detail["action"] == item.action and detail["success"] is True
        assert detail["operator_id"] == str(item.operator_id)
        snapshot = detail["disease"]
        assert snapshot["id"] == created["id"]
        assert snapshot["before_enabled"] is old and snapshot["after_enabled"] is new
        assert snapshot["keywords_changed"] is changed_words
        for value in (json.loads(audit["details"]), detail):
            assert not any(term in json.dumps(value).lower() for term in private_terms)


@pytest.mark.asyncio
async def test_two_writers_one_version(api):
    initial = body(await api.client.get(PATH, headers=api.admin, params={"page_size": 1}))
    assert len(initial["items"]) == 1 and initial["total"] == 3
    row = initial["items"][0]
    names = ["示例甲", "示例乙"]
    responses = await asyncio.gather(
        *(
            api.client.patch(
                PATH + "/" + row["id"],
                headers=api.admin,
                json={"version": row["version"], "name_zh": name},
            )
            for name in names
        )
    )
    assert sorted(res.status_code for res in responses) == [200, 409]
    for response, name in zip(responses, names, strict=True):
        if response.status_code == 409:
            no_success(api, response)
        else:
            assert body(response)["name_zh"] == name
            [saved] = await rows(
                api, "SELECT * FROM literature_disease WHERE id=:id", id=int(row["id"])
            )
            assert saved["name_zh"] == name and saved["version"] == row["version"] + 1
            assert json.loads(saved["keywords"]) == row["keywords"]


@pytest.mark.asyncio
async def test_failure_after_insert_rolls_back(api):
    body(await api.client.get(PATH, headers=api.admin))
    before = await inventory(api)
    with fail_insert(api, DISEASE):
        response = await api.client.post(PATH, headers=api.admin, json=SAMPLE)
    assert response.status_code == 503
    no_success(api, response)
    assert await inventory(api) == before
