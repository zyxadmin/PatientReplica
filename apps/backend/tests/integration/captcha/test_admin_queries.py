"""Query a migrated, disposable MySQL database through a real signed session."""

import json
from datetime import UTC, datetime
from io import StringIO

import pytest
import pytest_asyncio
from sqlalchemy import text
from test_sessions import SESSION, USER_ID, check, error, login, update
from test_sessions import env as env
from test_sessions import keys as keys
from test_sessions import migrated as migrated
from test_sessions import migration_dir as migration_dir

from app.core.logging import logger

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
BASE = "/api/v1/admin-users"
OPTIONS = BASE + "/options"
DETAIL = BASE + "/18"
ENDPOINTS = (BASE, OPTIONS, DETAIL)
CHOICE = {"id", "username", "real_name"}
ROW = CHOICE | {
    "departments",
    "is_admin",
    "version",
    "phone",
    "email",
    "status",
    "created_by",
    "created_by_name",
    "created_at",
}


async def snapshot(ctx):
    async with ctx.engine.connect() as db:
        return (await db.execute(text("SELECT * FROM admin_users ORDER BY id"))).all()


@pytest_asyncio.fixture
async def directory(env):
    # The existing fixture seeds a caller beyond JS's safe integer range.
    await login(env.c)
    try:
        async with env.engine.begin() as db:
            await db.execute(text("UPDATE admin_users SET created_at='2025-12-31 00:00:00'"))
            insert = text("""
                INSERT INTO admin_users
                  (id, username, real_name, phone, email, status, password_hash, created_by,
                   created_at, updated_at, password_updated_at)
                VALUES
                  (:id, :username, :name, :phone, :email, :status, 'private-hash', :creator,
                   :created, '2026-02-01 12:00:00', '2026-01-31 03:04:05')
            """)
            for n in range(1, 23):
                await db.execute(
                    insert,
                    dict(
                        id=n,
                        username=f"staff_{n:02d}" if n != 1 else "staffx01",
                        name="赵%一" if n == 1 else f"组员{n:02d}",
                        phone=f"138{n:08d}",
                        email=None if n == 1 else f"staff{n}@example.org",
                        status=n % 2,
                        creator=None if n == 1 else (1 if n % 3 == 0 else int(USER_ID)),
                        created=datetime(2026, 1, min(n, 21)),
                    ),
                )
        before = await snapshot(env)
        assert len(before) == 23
        yield env.c
        assert await snapshot(env) == before, "A query changed account data"
    finally:
        await update(env, "UPDATE admin_users SET created_by=NULL WHERE created_by IS NOT NULL")


async def fetch(c, path, **params):
    response = await c.get(path, params=params)
    check(response, 200)
    assert response.json()["code"] == "SUCCESS"
    assert "set-cookie" not in response.headers
    return response.json()["data"]


async def page(c, path, ids, total, **params):
    data = await fetch(c, path, **params)
    assert set(data) == {"page", "page_size", "total", "items"}
    assert data["page"] == params.get("page", 1)
    assert data["page_size"] == params.get("page_size", 10)
    assert data["total"] == total
    assert [row["id"] for row in data["items"]] == [str(i) for i in ids]
    for row in data["items"]:
        assert set(row) == (CHOICE if path == OPTIONS else ROW)
    return data["items"]


@pytest.mark.parametrize("path", [BASE, OPTIONS])
async def test_pagination_and_literal_search(directory, path):
    c = directory
    rows = await page(c, path, range(22, 12, -1), 23)
    assert rows[0]["username"] == "staff_22" and rows[0]["real_name"] == "组员22"
    await page(c, path, range(22, 2, -1), 23, page_size=20)
    await page(c, path, [2, 1, USER_ID], 23, page_size=20, page=2)
    await page(c, path, [], 23, page=4)
    await page(c, path, [21], 23, page_size=1, page=2)
    await page(c, path, range(22, 2, -2), 11, status=0)
    await page(c, path, [2], 11, status=0, page=2)
    name = "keyword" if path == OPTIONS else "real_name"
    username = "keyword" if path == OPTIONS else "username"
    await page(c, path, [1], 1, **{name: "%"})
    await page(c, path, [19, 17, 15, 13, 11], 5, status=1, **{name: "员1"})
    await page(c, path, range(9, 1, -1), 8, **{username: "AFF_0"})
    await page(c, path, [], 0, **{username: "absent"})


async def test_combined_filters_boundaries_and_sort(directory, capsys, monkeypatch):
    c = directory
    # The app starts in fixture setup, before pytest replaces stdout for the test call.
    stream = StringIO()
    monkeypatch.setattr(logger.handlers[0], "stream", stream)
    request_ids = []

    async def record_id(response):
        request_ids.append(response.headers["x-request-id"])

    monkeypatch.setitem(c.event_hooks, "response", [*c.event_hooks["response"], record_id])
    filters = dict(
        real_name="组员",
        username="STAFF_",
        status=0,
        created_by="1",
        created_at_start="2026-01-12T08:00:00+08:00",
        created_at_end="2026-01-19T00:00:00Z",
    )
    await page(c, BASE, [18, 12], 2, **filters)
    await page(c, BASE, [12], 1, **(filters | {"created_at_end": "2026-01-18T00:00:00Z"}))
    await page(c, BASE, [12, 18], 2, **filters, sort_order="asc", sort_by="created_at")
    await page(c, BASE, [USER_ID, 1], 23, sort_by="username", sort_order="desc", page_size=2)
    await page(c, BASE, [2, 3], 23, sort_by="username", sort_order="asc", page_size=2)
    await page(c, BASE, [18], 1, phone="13800000018")
    await page(c, BASE, [18], 1, email="STAFF18@EXAMPLE.ORG")
    await page(c, BASE, [], 0, phone="13800000018", email="staff12@example.org")
    await page(c, BASE, [], 0, username="staff_18", real_name="组员12")
    await page(c, BASE, [22, 20], 14, created_by=USER_ID, page_size=2)
    captured = capsys.readouterr()
    entries = [json.loads(line) for line in stream.getvalue().splitlines()]
    requests = [entry for entry in entries if entry["event"] == "http_request"]
    assert request_ids and [entry["request_id"] for entry in requests] == request_ids
    assert all(entry["operation"] == "list_admin_users" for entry in requests)
    logs = (stream.getvalue() + captured.out + captured.err).lower()
    for private in ("13800000018", "staff18", "staff12"):
        assert private not in logs


async def test_full_contacts_and_no_private_fields(directory):
    c = directory
    # Disabled target belongs to a different administrator.
    [row] = await page(c, BASE, [18], 1, username="staff_18")
    created = row.pop("created_at")
    assert datetime.fromisoformat(created) == datetime(2026, 1, 18, tzinfo=UTC)
    assert row == dict(
        id="18",
        departments=[],
        is_admin=False,
        version=1,
        username="staff_18",
        real_name="组员18",
        status=0,
        phone="13800000018",
        email="staff18@example.org",
        created_by="1",
        created_by_name="赵%一",
    )
    detail = await fetch(c, DETAIL)
    assert datetime.fromisoformat(detail.pop("updated_at")) == datetime(2026, 2, 1, 12, tzinfo=UTC)
    changed = datetime.fromisoformat(detail.pop("password_updated_at"))
    assert changed == datetime(2026, 1, 31, 3, 4, 5, tzinfo=UTC)
    assert detail == row | {"created_at": created, "memberships": []}
    await page(c, BASE, [USER_ID], 1, is_admin=True)
    first = await fetch(c, BASE + "/1")
    assert first["email"] is first["created_by"] is first["created_by_name"] is None
    assert (await fetch(c, BASE + "/" + USER_ID))["id"] == USER_ID
    error(await c.get(BASE + "/999"), 404, "ADMIN_USER_NOT_FOUND")


async def test_validation(directory):
    c = directory
    bad = [{"page": 0}, {"page_size": 0}, {"page_size": 21}, {"status": 2}]
    for path in [BASE, OPTIONS]:
        for params in bad:
            error(await c.get(path, params=params), 422, "COMMON_VALIDATION_ERROR")
    for params in [
        {"sort_by": "password_hash"},
        {"sort_order": "invalid"},
        {"created_by": "zero"},
        {"created_at_start": "2026-02-01T00:00:00"},
        {"created_at_start": "2026-02-01T00:00:00Z", "created_at_end": "2026-01-01T00:00:00Z"},
        {"phone": "138000"},
        {"email": "not-an-email"},
    ]:
        error(await c.get(BASE, params=params), 422, "COMMON_VALIDATION_ERROR")
    for value in ["0", "invalid", "9223372036854775808"]:
        error(await c.get(BASE + "/" + value), 422, "COMMON_VALIDATION_ERROR")


@pytest.mark.parametrize("path", ENDPOINTS)
async def test_authentication_on_each_route(env, path):
    c = env.c
    error(await c.get(path), 401, "AUTH_UNAUTHORIZED")
    raw, _ = await login(c)
    headers = {"Cookie": SESSION + "=" + raw}
    await update(env, "UPDATE admin_users SET status=0")
    error(await c.get(path, headers=headers), 401, "AUTH_UNAUTHORIZED")
    await update(env, "UPDATE admin_users SET status=1, password_version=8")
    error(await c.get(path, headers=headers), 401, "AUTH_UNAUTHORIZED")
    await update(env, "UPDATE admin_users SET password_version=7")
    env.clock[0] += 28800
    error(await c.get(path, headers=headers), 401, "AUTH_UNAUTHORIZED")


async def test_database_unavailable(env, migrated):
    await login(env.c)
    migrated.stop()
    try:
        for path in ENDPOINTS:
            error(await env.c.get(path), 503, "AUTH_DEPENDENCY_UNAVAILABLE")
    finally:
        migrated.start()
