"""Observe actual MySQL waiting statements; no sleeps as a substitute for a lock."""

import asyncio
import re

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.util import await_only

from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import (
    EDIT,
    UPDATE,
    USERS,
    messages,
    registration,
    rows,
    state,
)
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]
INDEX = "ix_admin_users_active_admin"


def locks(api):
    return [(q, p) for q, p in api.calls if re.search(r"for\s+update", q, re.I)]


async def check_lock(api, expected):
    query, params = locks(api)[0]
    sql = " ".join(query.lower().replace(chr(96), "").split())
    assert "admin_users" in sql and "order by" in sql and "is_admin" in sql and "status" in sql
    assert "skip locked" not in sql and "nowait" not in sql and "count(" not in sql
    async with api.db.connect() as db:
        plan = (await db.exec_driver_sql("EXPLAIN " + query, params)).mappings().one()
        assert plan["key"] == INDEX and "filesort" not in (plan["Extra"] or "").lower()
        assert list((await db.exec_driver_sql(query, params)).scalars()) == expected


async def waiting(api, task):
    async with asyncio.timeout(8):
        while not task.done():
            for row in await rows(api, "SHOW FULL PROCESSLIST"):
                sql = (row["Info"] or "").lower()
                if "admin_users" in sql and "for update" in sql:
                    return
            await asyncio.sleep(0.02)
    result = await task
    pytest.fail(f"Expected a waiting account lock, got HTTP {result.status_code}")


async def cancel(*tasks):
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_lock_observer_positive_control(api):
    # Exercise the instrumentation before the PATCH endpoints exist.
    statement = "SELECT id FROM admin_users WHERE is_admin=1 AND status=1 ORDER BY id FOR UPDATE"
    async with api.db.begin() as db:
        await db.execute(text(statement))
        task = asyncio.create_task(rows(api, statement))
        try:
            await waiting(api, task)
            assert not task.done()
        except BaseException:
            await cancel(task)
            raise
    assert await task == [{"id": 33}]
    await check_lock(api, [33])


async def test_creation_locks_all_active_admins_first(api):
    await api.write("UPDATE admin_users SET is_admin=1 WHERE id IN (11,44)")
    api.calls.clear()
    body(await api.client.post(USERS, headers=api.admin, json=registration()), 201)
    await check_lock(api, [11, 33])


@pytest.mark.parametrize("disable", [True, False])
async def test_mutual_changes_serialize_and_recheck(api, disable):
    await api.write("UPDATE admin_users SET is_admin=1 WHERE id IN (11,44)")
    suffix, data = ("/status", {"status": 0}) if disable else ("", {"is_admin": False})
    payload = data | {"version": 1}
    locked, release = asyncio.Event(), asyncio.Event()

    def pause_first(conn, cursor, sql, params, ctx, many):
        if not locked.is_set() and "for update" in sql.lower():
            locked.set()
            await_only(asyncio.wait_for(release.wait(), 12))

    event.listen(api.db.sync_engine, "after_cursor_execute", pause_first)
    api.calls.clear()
    first = asyncio.create_task(api.client.patch(EDIT + suffix, headers=api.admin, json=payload))
    signal = asyncio.create_task(locked.wait())
    tasks = [first, signal]
    try:
        await asyncio.wait(tasks, timeout=8, return_when=asyncio.FIRST_COMPLETED)
        if first.done():
            pytest.fail(f"First request did not stop at lock: HTTP {(await first).status_code}")
        assert locked.is_set()
        common = locks(api)[0]
        # A normal account and a disabled admin must remain independently lockable.
        async with api.db.connect() as db:
            # IN (...) scans the full four-row fixture on MySQL, touching unrelated locks.
            probe = text("SELECT id FROM admin_users WHERE id=:uid FOR UPDATE NOWAIT")
            for uid in (22, 44):
                assert await db.scalar(probe, {"uid": uid}) == uid
            for uid in (11, 33):
                with pytest.raises(OperationalError) as error:
                    await db.scalar(probe, {"uid": uid})
                assert error.value.orig.args[0] == 3572
        second_start = len(locks(api))
        second = asyncio.create_task(
            api.client.patch(USERS + "/33" + suffix, headers=api.user, json=payload)
        )
        tasks.append(second)
        await waiting(api, second)
        assert locks(api)[second_start] == common
        release.set()
        winner, loser = await asyncio.wait_for(asyncio.gather(first, second), 12)
        body(winner)
        if disable:
            body(loser, 401, "AUTH_UNAUTHORIZED")
        else:
            body(loser, 403, "AUTH_FORBIDDEN")
        assert await rows(api, "SELECT id FROM admin_users WHERE is_admin=1 AND status=1") == [
            {"id": 33}
        ]
        assert await rows(api, "SELECT version FROM admin_users WHERE id=33") == [{"version": 1}]
        assert [e.request_id for e in api.logs if e.success] == [winner.headers["x-request-id"]]
        await check_lock(api, [33])
    finally:
        release.set()
        await cancel(*tasks)
        event.remove(api.db.sync_engine, "after_cursor_execute", pause_first)


async def test_password_version_changes_during_wait(api):
    async with api.db.begin() as db:
        await db.execute(text("UPDATE admin_users SET password_version=8 WHERE id=33"))
        task = asyncio.create_task(
            api.client.patch(EDIT, headers=api.admin, json={"version": 1, "is_admin": True})
        )
        try:
            await waiting(api, task)
        except BaseException:
            await cancel(task)
            raise
    body(await asyncio.wait_for(task, 8), 401, "AUTH_UNAUTHORIZED")
    assert await rows(api, "SELECT version,is_admin FROM admin_users WHERE id=11") == [
        {"version": 1, "is_admin": 0}
    ]
    assert not any(e.success for e in api.logs)


@pytest.mark.parametrize("deadlock", [False, True])
async def test_innodb_conflict_rolls_back(api, deadlock):
    before = await state(api)
    errors = []

    def observe(ctx):
        errors.append(ctx.original_exception.args[0])

    def timeout(dbapi, record, proxy):
        cursor = dbapi.cursor()
        cursor.execute("SET SESSION innodb_lock_wait_timeout=3")
        cursor.close()

    sync = api.db.sync_engine
    event.listen(sync, "handle_error", observe)
    async with api.db.connect() as blocker:
        await blocker.execute(
            text("UPDATE admin_users SET version=version+1 WHERE id IN (11,22,44)")
        )
        # More undo records make the blocking transaction heavier than the request.
        if deadlock:
            await blocker.execute(text("UPDATE roles SET version=version+1"))
        event.listen(sync, "checkout", timeout)
        task = asyncio.create_task(
            api.client.patch(EDIT, headers=api.admin, json={"version": 1, "real_name": "Lost"})
        )
        try:
            await waiting(api, task)
            if deadlock:
                await blocker.execute(text("SELECT id FROM admin_users WHERE id=33 FOR UPDATE"))
            response = await asyncio.wait_for(task, 8)
            assert response.status_code == 409 and response.json()["data"] is None
            assert (1213 if deadlock else 1205) in errors
            [failure] = messages(api, response, [UPDATE], False)
            for secret in (
                "Lost",
                "fixture-hash",
                api.admin["X-CSRF-Token"],
                api.admin["Cookie"].split("=", 1)[1],
            ):
                assert secret not in failure.model_dump_json()
        finally:
            await cancel(task)
            event.remove(sync, "checkout", timeout)
            event.remove(sync, "handle_error", observe)
            await blocker.rollback()
    assert await state(api) == before
