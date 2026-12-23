"""Exercise the ASGI application with signed sessions and a disposable MySQL database."""

import asyncio
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.main import create_app
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import KeyRing

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
ROOT = "/api/v1/medical-institutions"
NEXT = ROOT + "/next-code"
SUMMARY = ROOT + "/summary"
ORIGIN = "https://admin.example.test"
BASE = {"institution_name": "虚构甲医院", "institution_type": 1}
CONTACT = {
    "contact_name": "测试对接人",
    "contact_phone": "0571-76541234 转 801",
    "remark": "虚构备注",
}
FULL = BASE | CONTACT | {"province": "浙江省", "city": "杭州市", "hospital_grade": 1}


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = Path(__file__).resolve().parents[2]
    tmp = tmp_path_factory.mktemp("institution-db")
    for name in ("app", "migrations"):
        shutil.copytree(root / name, tmp / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(root / "alembic.ini", tmp)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = KeyRing(
        "test", private, {"test": private.public_key()}, "test", "admin", secrets.token_bytes(32)
    )
    return tmp, keys


@pytest.fixture
def migrated(mysql, workspace):
    tmp, keys = workspace
    if not (tmp / "ready").exists():
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=tmp, check=True, timeout=45
        )
        (tmp / "ready").touch()
    return mysql.settings, keys


@pytest_asyncio.fixture
async def api(migrated):
    settings, keys = migrated
    cfg = Settings(
        _env_file=None,
        **(
            settings.model_dump()
            | {
                "trusted_origins": (ORIGIN,),
                "captcha_secret": secrets.token_hex(32),
                "rate_limit_secret": secrets.token_hex(32),
                "redis_url": "redis://:unused@127.0.0.1:1/0",
            }
        ),
    )
    engine = create_engine(settings)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text("SELECT DATABASE()")) == settings.mysql_database
            await db.execute(text("DELETE FROM admin_users"))
            await db.execute(text("DELETE FROM operation_logs"))
            await db.execute(
                text("""INSERT INTO admin_users
                (id,username,real_name,phone,is_admin,password_hash,created_at,updated_at,password_updated_at)
                VALUES (:id,:name,'测试管理员',:phone,1,'fixture',
                        UTC_TIMESTAMP(),UTC_TIMESTAMP(),UTC_TIMESTAMP())"""),
                [{"id": i, "name": f"tester{i}", "phone": f"1390000000{i}"} for i in (1, 2)],
            )
            if "medical_institution" in await db.scalars(text("SHOW TABLES")):
                await db.execute(text("DELETE FROM medical_institution"))
        app = create_app(cfg)
        app.state.settings = cfg
        app.state.sessions = session_factory(engine)
        messages = []
        app.state.operation_publisher = SimpleNamespace(submit=messages.append)
        # Supply valid signed sessions without invoking login, external queues or Redis.
        app.state.auth = Authentication(
            cfg, keys, app.state.sessions, None, "", asyncio.Semaphore(1)
        )

        def headers(user, version=1):
            token, who = keys.issue(user, version)
            return {
                "Origin": ORIGIN,
                "Cookie": f"__Host-pr_session={token}",
                "X-CSRF-Token": keys.csrf(who),
            }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN
        ) as client:
            yield SimpleNamespace(
                c=client,
                a=headers(1),
                b=headers(2),
                stale=headers(1, 2),
                db=engine,
                messages=messages,
            )
    finally:
        await engine.dispose()


def data(response, status=200):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["request_id"] == response.headers["x-request-id"]
    if status >= 400:
        assert body["data"] is None
        assert body["code"] != "SUCCESS"
        return body["code"]
    assert body["code"] == "SUCCESS"
    assert "no-store" in response.headers["cache-control"]
    return body["data"]


async def create(api, fields):
    return data(await api.c.post(ROOT, headers=api.a, json=fields), 201)


async def test_global_summary(api):
    async def check(headers, total, enabled, disabled):
        messages = list(api.messages)
        statements = []

        def observe(conn, cursor, statement, params, context, many):
            if "medical_institution" in statement.lower():
                statements.append(statement.strip().lower())

        event.listen(api.db.sync_engine, "before_cursor_execute", observe)
        try:
            result = data(await api.c.get(SUMMARY, headers={"Cookie": headers["Cookie"]}))
        finally:
            event.remove(api.db.sync_engine, "before_cursor_execute", observe)
        assert len(statements) == 1 and statements[0].startswith("select")
        assert api.messages == messages
        assert result == {"total": total, "enabled_count": enabled, "disabled_count": disabled}
        assert all(type(count) is int for count in result.values())

    await check(api.a, 0, 0, 0)
    first = await create(api, FULL)
    await check(api.b, 1, 1, 0)
    status_path = f"{ROOT}/{first['id']}/status"
    data(await api.c.patch(status_path, headers=api.b, json={"status": 0}))
    await check(api.a, 1, 0, 1)
    # Cross the default list page boundary with unequal counts.
    for index in range(20):
        await create(
            api, BASE | {"institution_name": f"虚构分院{index}", "status": int(index < 17)}
        )
    await check(api.b, 21, 17, 4)
    data(await api.c.patch(status_path, headers=api.a, json={"status": 1}))
    await check(api.b, 21, 18, 3)
    messages = list(api.messages)
    for params in ({"status": 0}, {"city": "杭州市"}, {"page": 1}, {"page_size": 5}):
        response = await api.c.get(SUMMARY, headers=api.a, params=params)
        assert data(response, 422) == "COMMON_VALIDATION_ERROR"
    assert api.messages == messages


async def test_summary_requires_current_admin(api):
    async with api.db.begin() as db:
        await db.execute(text("UPDATE admin_users SET status=0 WHERE id=2"))
    for headers in ({}, api.stale, api.b):
        assert data(await api.c.get(SUMMARY, headers=headers), 401) == "AUTH_UNAUTHORIZED"
    assert not api.messages


async def test_summary_database_failure(api):
    def fail_read(conn, cursor, statement, params, context, many):
        if "medical_institution" in statement.lower():
            raise SQLAlchemyError("simulated read failure")

    event.listen(api.db.sync_engine, "before_cursor_execute", fail_read)
    try:
        response = await api.c.get(SUMMARY, headers=api.a)
        assert data(response, 503) == "INSTITUTION_UNAVAILABLE"
        assert "simulated read failure" not in response.text
    finally:
        event.remove(api.db.sync_engine, "before_cursor_execute", fail_read)
    assert not api.messages


async def test_lifecycle(api):
    c = api.c
    for h in (api.a, api.b):
        assert data(await c.get(NEXT, headers=h)) == {"institution_code": "MI000001"}
    assert data(await c.get(ROOT, headers=api.a)) == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
    }
    record = await create(api, FULL)
    assert set(record) == set(FULL) | {
        "id",
        "status",
        "institution_code",
        "created_at",
        "updated_at",
    }
    assert record == record | FULL | {"status": 1, "institution_code": "MI000001"}
    assert record["id"].isdecimal() and record["created_at"].endswith("Z")
    path = ROOT + "/" + record["id"]
    assert data(await c.get(path, headers=api.b)) == record
    renamed = data(
        await c.patch(path, headers=api.b, json={"institution_name": "示例乙", "city": None})
    )
    assert renamed["institution_code"] == "MI000001" and renamed["city"] is None
    assert renamed["contact_phone"] == CONTACT["contact_phone"]
    inactive = data(await c.patch(path + "/status", headers=api.a, json={"status": 0}))
    assert inactive["status"] == 0 and inactive["institution_name"] == "示例乙"
    assert data(await c.patch(path + "/status", headers=api.b, json={"status": 0})) == inactive
    data(await c.patch(path, headers=api.b, json={"remark": "不允许"}), 409)
    data(
        await c.patch(path + "/status", headers=api.b, json={"status": 1, "remark": "不允许"}), 422
    )
    data(await c.post(ROOT, headers=api.a, json=BASE | {"institution_name": " 示例乙 "}), 409)
    assert (await c.delete(path, headers=api.a)).status_code == 405
    assert data(await c.get(path, headers=api.b)) == inactive
    branch = await create(api, BASE | {"institution_name": "示例乙分院"})
    assert branch["institution_code"] == "MI000002"
    assert data(await c.patch(path + "/status", headers=api.b, json={"status": 1}))["status"] == 1
    data(await c.patch(path, headers=api.a, json={"institution_name": "示例乙分院"}), 409)
    changed = data(await c.patch(path, headers=api.a, json={"hospital_grade": 10}))
    assert changed["hospital_grade"] == 10 and changed["institution_name"] == "示例乙"
    assert data(await c.get(path, headers=api.b)) == changed


async def test_queries_and_privacy(api):
    c = api.c
    first = await create(api, FULL)
    second = await create(
        api,
        {
            "institution_type": 6,
            "institution_name": "测试%_体检中心",
            "status": 0,
            "contact_phone": "13812345678",
        },
    )
    third = await create(
        api,
        {"institution_type": 99, "institution_name": "测试其他体检中心", "contact_phone": "123"},
    )
    assert second["hospital_grade"] is None

    async def query(**params):
        response = await c.get(ROOT, headers=api.b, params=params)
        page = data(response)
        for item in page["items"]:
            assert "remark" not in item
            assert (
                "7654" not in item["contact_phone"] and "13812345678" not in item["contact_phone"]
            )
        return page

    rows = (await query())["items"]
    assert [row["id"] for row in rows] == [third["id"], second["id"], first["id"]]
    assert all(set(row) == set(first) - {"remark"} for row in rows)
    assert rows[0]["contact_phone"] and set(rows[0]["contact_phone"]) == {"*"}
    assert rows[1]["contact_phone"] == "138****5678"
    assert "*" in rows[2]["contact_phone"] and "7654" not in rows[2]["contact_phone"]
    assert "801" not in rows[2]["contact_phone"]
    assert rows[2]["contact_name"] == FULL["contact_name"]
    assert (await query(institution_name="%_"))["items"] == [rows[1]]
    for field in (
        "province",
        "city",
        "institution_type",
        "institution_code",
        "hospital_grade",
        "status",
    ):
        filtered = await query(**{field: first[field]})
        expected = [r for r in rows if r[field] == first[field]]
        assert filtered["items"] == expected and filtered["total"] == len(expected)
    assert (await query(status=0, city="杭州市"))["total"] == 0
    assert (await query(institution_name="体检", page_size=1, page=2))["items"] == [rows[1]]
    assert await query(page=4, page_size=1) == {"items": [], "page": 4, "page_size": 1, "total": 3}
    for params in (
        {"page": 0},
        {"page_size": 101},
        {"status": 2},
        {"institution_type": 9},
        {"hospital_grade": 0},
    ):
        data(await c.get(ROOT, headers=api.a, params=params), 422)
    empty = await create(api, BASE | {"institution_name": "无联系人分院"})
    assert (await c.get(ROOT, headers=api.b)).json()["data"]["items"][0]["contact_phone"] is None
    for item, expected_phone in (
        (first, CONTACT["contact_phone"]),
        (second, "13812345678"),
        (third, "123"),
        (empty, None),
    ):
        detail = data(await c.get(ROOT + "/" + item["id"], headers=api.b))
        assert detail["contact_phone"] == expected_phone


async def test_page_snapshot_during_insert(api):
    original = await create(api, BASE)
    # Commit a second connection's pending insert between the first institution
    # SELECT and any further reads used to build the same response.
    async with api.db.connect() as writer:
        await writer.execute(
            text("""INSERT INTO medical_institution
            (institution_code,institution_name,institution_type)
            VALUES ('MI000002','并发分院',1)""")
        )

        def commit_after_read(conn, cursor, statement, params, context, many):
            sql = statement.lower()
            if (
                writer.in_transaction()
                and sql.lstrip().startswith("select")
                and "medical_institution" in sql
            ):
                conn.connection.dbapi_connection.run_async(lambda _: writer.commit())

        event.listen(api.db.sync_engine, "after_cursor_execute", commit_after_read)
        try:
            page = data(await api.c.get(ROOT, headers=api.a))
        finally:
            event.remove(api.db.sync_engine, "after_cursor_execute", commit_after_read)
        assert not writer.in_transaction()
    assert page["total"] == 1
    assert [item["id"] for item in page["items"]] == [original["id"]]
    fresh = data(await api.c.get(ROOT, headers=api.a))
    assert fresh["total"] == len(fresh["items"]) == 2
    assert fresh["items"][0]["institution_name"] == "并发分院"


async def test_validation(api):
    c = api.c
    for fields in (
        {},
        {"institution_name": "示例"},
        {"institution_type": 1},
        BASE | {"institution_name": "  "},
    ):
        data(await c.post(ROOT, headers=api.a, json=fields), 422)
    row = await create(api, BASE)
    path = ROOT + "/" + row["id"]
    for invalid in (
        {"id": "2"},
        {"institution_code": "MI000002"},
        {"institution_type": 9},
        {"institution_type": True},
        {"institution_type": None},
        {"hospital_grade": 0},
        {"hospital_grade": 11},
        {"contact_phone": 123},
        {"contact_phone": "138****5678"},
        {"created_at": None},
        {"institution_name": "甲" * 129},
        {"province": "省" * 33},
        {"contact_name": "乙" * 65},
        {"contact_phone": "0" * 33},
        {"remark": "长" * 256},
    ):
        data(await c.post(ROOT, headers=api.a, json=FULL | invalid), 422)
        data(await c.patch(path, headers=api.a, json=invalid), 422)
    for fields in ({}, {"status": 0}, {"institution_name": None}):
        data(await c.patch(path, headers=api.a, json=fields), 422)
    for status in (True, 2, None):
        data(await c.patch(path + "/status", headers=api.a, json={"status": status}), 422)
    assert data(await c.get(path, headers=api.a)) == row
    assert data(await c.get(ROOT, headers=api.a))["total"] == 1
    missing = ROOT + "/18446744073709551615"
    data(await c.get(missing, headers=api.a), 404)
    data(await c.patch(missing, headers=api.a, json=BASE), 404)
    data(await c.patch(missing + "/status", headers=api.a, json={"status": 0}), 404)
    data(await c.get(ROOT + "/18446744073709551616", headers=api.a), 422)


async def test_access_and_no_side_effects(api):
    c = api.c
    row = await create(api, FULL)
    path = ROOT + "/" + row["id"]
    writes = [
        ("POST", ROOT, BASE | {"institution_name": "越权新建分院"}),
        ("PATCH", path, {"remark": "修改"}),
        ("PATCH", path + "/status", {"status": 0}),
    ]

    async def assert_unchanged():
        async with api.db.connect() as db:
            saved = await db.execute(
                text("SELECT institution_name, remark, status FROM medical_institution")
            )
            assert saved.all() == [(FULL["institution_name"], FULL["remark"], 1)]

    for method, url, body in writes:
        for headers in (
            {"Cookie": api.a["Cookie"], "Origin": ORIGIN},
            api.a | {"Origin": "https://other.example.test"},
            api.a | {"X-CSRF-Token": api.b["X-CSRF-Token"]},
        ):
            data(await c.request(method, url, headers=headers, json=body), 403)
            await assert_unchanged()
    async with api.db.begin() as db:
        await db.execute(text("UPDATE admin_users SET status=0 WHERE id=2"))
    for headers in ({}, api.b, api.stale):
        for method, url, body in writes + [("GET", url, None) for url in (ROOT, NEXT, path)]:
            response = await c.request(method, url, headers=headers, json=body)
            data(response, 401)
            assert all(value not in response.text for value in CONTACT.values())
            await assert_unchanged()
    assert data(await c.get(path, headers=api.a)) == row
    assert data(await c.get(ROOT, headers=api.a))["total"] == 1
    async with api.db.connect() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM operation_logs")) == 0
    assert [m.action for m in api.messages] == ["medical_institutions.create"]


def failed(message, response, action, reason):
    assert message.success is False
    assert message.action == "medical_institutions." + action
    assert message.request_id == response.headers["x-request-id"]
    assert message.details.model_dump() == {"error_code": reason[0], "error_message": reason[1]}


async def test_two_creators(api):
    async def pair(name):
        return await asyncio.gather(
            api.c.post(ROOT, headers=api.a, json=BASE),
            api.c.post(ROOT, headers=api.b, json=BASE | {"institution_name": name}),
        )

    results = await pair("其他机构")
    assert {data(r, 201)["institution_code"] for r in results} == {"MI000001", "MI000002"}
    results = await asyncio.gather(
        *(
            api.c.post(ROOT, headers=h, json=BASE | {"institution_name": "同名分院"})
            for h in (api.a, api.b)
        )
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    assert data(await api.c.get(ROOT, headers=api.b))["total"] == 3
    successes = [m for m in api.messages if m.success]
    assert len(successes) == len({m.details.institution_code for m in successes}) == 3
    [conflict] = [r for r in results if r.status_code == 409]
    [failure] = [m for m in api.messages if not m.success]
    failed(failure, conflict, "create", ("INSTITUTION_NAME_CONFLICT", "医疗机构名称已存在"))


async def test_conflicting_insert_and_concurrent_disable(api):
    async with api.db.connect() as db:
        assert "medical_institution" in await db.scalars(text("SHOW TABLES"))

    # Hold a real uncommitted write until the other request reaches the same row.
    # A stale non-locking read must not authorize the subsequent edit.
    async def compete(sql, request, trigger):
        observed = asyncio.Event()

        def observe(conn, cursor, statement, params, context, many):
            normalized = statement.lower().replace("`", "")
            if "medical_institution" in normalized and trigger(normalized):
                observed.set()

        async with api.db.begin() as db:
            await db.execute(text(sql))
            event.listen(api.db.sync_engine, "before_cursor_execute", observe)
            task = asyncio.create_task(request)
            try:
                await asyncio.wait_for(observed.wait(), timeout=5)
            finally:
                event.remove(api.db.sync_engine, "before_cursor_execute", observe)
                if not observed.is_set():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        return await asyncio.wait_for(task, timeout=8)

    response = await compete(
        """INSERT INTO medical_institution(institution_code,institution_name,institution_type)
           VALUES ('MI000001','已抢先保存',1)""",
        api.c.post(ROOT, headers=api.a, json=BASE),
        lambda s: "insert into" in s or "for update" in s,
    )
    record = data(response, 201)
    assert record["institution_code"] == "MI000002"
    path = ROOT + "/" + record["id"]
    response = await compete(
        "UPDATE medical_institution SET status=0 WHERE institution_code='MI000002'",
        api.c.patch(path, headers=api.b, json={"remark": "不应保存"}),
        lambda s: "for update" in s or s.lstrip().startswith("update"),
    )
    data(response, 409)
    current = data(await api.c.get(path, headers=api.a))
    assert current["status"] == 0 and current["remark"] is None
    created, failure = api.messages
    assert created.success and created.action == "medical_institutions.create"
    assert created.details.institution_code == "MI000002"
    failed(failure, response, "update", ("INSTITUTION_DISABLED", "医疗机构已停用，请先启用"))


async def test_code_exhaustion(api):
    async with api.db.begin() as db:
        await db.execute(
            text("""INSERT INTO medical_institution
            (institution_code,institution_name,institution_type,status)
            VALUES ('MI999999','最后一家',1,0)""")
        )
    data(await api.c.get(NEXT, headers=api.a), 409)
    response = await api.c.post(ROOT, headers=api.a, json=BASE)
    data(response, 409)
    assert data(await api.c.get(ROOT, headers=api.a))["total"] == 1
    [failure] = api.messages
    failed(failure, response, "create", ("INSTITUTION_CODE_EXHAUSTED", "机构编码已用尽"))


async def test_rollback_publishes_only_failure(api):
    def interrupt(conn):
        raise SQLAlchemyError("simulated commit failure")

    event.listen(api.db.sync_engine, "commit", interrupt)
    try:
        response = await api.c.post(ROOT, headers=api.a, json=FULL)
        data(response, 503)
    finally:
        event.remove(api.db.sync_engine, "commit", interrupt)
    [failure] = api.messages
    reason = ("INSTITUTION_UNAVAILABLE", "医疗机构服务暂不可用")
    failed(failure, response, "create", reason)
    assert data(await api.c.get(ROOT, headers=api.a))["total"] == 0
    row = await create(api, FULL)
    path = ROOT + "/" + row["id"]
    api.messages.clear()
    for suffix, body in (("", {"remark": "回滚内容"}), ("/status", {"status": 0})):
        event.listen(api.db.sync_engine, "commit", interrupt)
        try:
            response = await api.c.patch(path + suffix, headers=api.b, json=body)
            data(response, 503)
        finally:
            event.remove(api.db.sync_engine, "commit", interrupt)
        assert data(await api.c.get(path, headers=api.a)) == row
        [failure] = api.messages
        failed(failure, response, "disable" if suffix else "update", reason)
        api.messages.clear()


async def test_contact_only_update(api, monkeypatch):
    monkeypatch.setenv("PR_BROKER_PASSWORD", secrets.token_hex(32))
    from app.modules.operation_logs.consumer import store

    row = await create(api, FULL)
    path = ROOT + "/" + row["id"]
    api.messages.clear()
    phone = "021-00000000 转 123"
    response = await api.c.patch(path, headers=api.b, json={"contact_phone": phone})
    data(response)
    assert data(await api.c.get(path, headers=api.a))["contact_phone"] == phone
    assert len(api.messages) == 1
    msg = api.messages[0]
    assert msg.action == "medical_institutions.update" and msg.operator_id == 2
    assert msg.request_id == response.headers["x-request-id"]
    snapshot = {k: row[k] for k in ("id", "institution_code", "institution_name")}
    assert msg.details.model_dump() == snapshot
    assert not any(value in msg.model_dump_json() for value in (*CONTACT.values(), phone))
    data(await api.c.patch(path, headers=api.b, json={"contact_phone": phone}))
    assert api.messages == [msg]
    await store(msg)
    root = "/api/v1/operation-logs"
    page = data(await api.c.get(root, headers=api.a))
    assert page["total"] == 1
    detail = data(await api.c.get(root + "/" + page["items"][0]["id"], headers=api.a))
    assert detail["institution"] == snapshot and detail["details"] is None


async def test_institution_history(api, monkeypatch):
    # Capture at the API boundary, then exercise the actual worker store and deduplication.
    monkeypatch.setenv("PR_BROKER_PASSWORD", secrets.token_hex(32))
    from app.modules.operation_logs.consumer import store
    from app.modules.operation_logs.events import Event

    logs = "/api/v1/operation-logs"
    c = api.c
    old = FULL["institution_name"]
    new = "演示甲医院分院"
    created = await c.post(ROOT, headers=api.a, json=FULL)
    row = data(created, 201)
    path = ROOT + "/" + row["id"]
    data(await c.get(NEXT, headers=api.a))
    data(await c.get(ROOT, headers=api.a))
    data(await c.get(path, headers=api.b))
    duplicate = await c.post(ROOT, headers=api.a, json=FULL)
    assert data(duplicate, 409) == "INSTITUTION_NAME_CONFLICT"
    data(await c.patch(path, headers=api.a, json=CONTACT))
    edited = await c.patch(path, headers=api.b, json={"institution_name": new})
    data(edited)
    disabled = await c.patch(path + "/status", headers=api.a, json={"status": 0})
    data(disabled)
    data(await c.patch(path + "/status", headers=api.a, json={"status": 0}))
    blocked = await c.patch(path, headers=api.b, json=CONTACT)
    assert data(blocked, 409) == "INSTITUTION_DISABLED"
    enabled = await c.patch(path + "/status", headers=api.b, json={"status": 1})
    data(enabled)
    assert len(api.messages) == len({m.event_id for m in api.messages}) == 6
    expected = {}
    for message, (action, who, name, response, reason) in zip(
        api.messages,
        [
            ("create", 1, old, created, None),
            ("create", 1, None, duplicate, ("INSTITUTION_NAME_CONFLICT", "医疗机构名称已存在")),
            ("update", 2, new, edited, None),
            ("disable", 1, new, disabled, None),
            ("update", 2, None, blocked, ("INSTITUTION_DISABLED", "医疗机构已停用，请先启用")),
            ("enable", 2, new, enabled, None),
        ],
        strict=True,
    ):
        wire = message.model_dump_json()
        assert not any(secret in wire for secret in CONTACT.values())
        received = Event.model_validate_json(wire)
        assert received.request_id == response.headers["x-request-id"]
        assert received.operator_id == who and received.operator_name == "测试管理员"
        assert received.action == "medical_institutions." + action
        snapshot = error = None
        if reason is None:
            assert received.success
            snapshot = {"id": row["id"], "institution_code": "MI000001", "institution_name": name}
            assert received.details.model_dump() == snapshot
        else:
            failed(received, response, action, reason)
            error = {"error_code": reason[0], "error_message": reason[1]}
        expected[received.action, received.success] = (received.request_id, snapshot, error)
        await store(received)
    await store(api.messages[0])
    await store(api.messages[1])
    params = {"module": "medical_institutions"}
    page = data(await c.get(logs, headers=api.a, params=params))
    assert page["total"] == len(page["items"]) == 6
    assert {(item["action"], item["success"]) for item in page["items"]} == set(expected)
    for item in page["items"]:
        assert "details" not in item and "institution" not in item
        detail = data(await c.get(logs + "/" + item["id"], headers=api.b))
        rid, snapshot, error = expected.pop((item["action"], item["success"]))
        assert detail["success"] is item["success"] and detail["action"] == item["action"]
        assert detail["request_id"] == rid and detail["institution"] == snapshot
        assert detail["details"] == error
    assert not expected
    summary = data(await c.get(logs + "/summary", headers=api.b, params=params))
    assert (summary["total"], summary["success_count"], summary["failure_count"]) == (6, 4, 2)
    assert summary["top_modules"] == [
        {"module": "medical_institutions", "module_name": "医疗机构", "count": 6}
    ]
    filtered = await c.get(logs, headers=api.a, params={"action": "medical_institutions.enable"})
    assert data(filtered)["total"] == 1
    assert len(api.messages) == 6
