"""Shared observations for isolated S4/S5 HTTP writes."""

import asyncio
import os
import subprocess
import sys
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.util import await_only

from app.core.logging import logger
from tests.integration.rbac.test_admin_broker import SEND
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_admin_locking import cancel, check_lock, locks, waiting


@contextmanager
def fail_insert(api, table):
    seen = []

    def fail(conn, cursor, sql, params, ctx, many):
        if sql.lower().replace(chr(96), "").strip().startswith("insert into " + table):
            seen.append(table)
            raise SQLAlchemyError("forced after insert")

    engine = api.db.sync_engine
    event.listen(engine, "after_cursor_execute", fail)
    try:
        yield
        assert seen == [table]
    finally:
        event.remove(engine, "after_cursor_execute", fail)


async def snapshot(api):
    return [
        await rows(api, f"SELECT * FROM {table} ORDER BY 1,2")
        for table in (
            "admin_users",
            "departments",
            "roles",
            "user_departments",
            "user_roles",
            "role_permissions",
            "operation_logs",
        )
    ]


def emitted(api, response, success, *private):
    rid = response.headers["x-request-id"]
    batch = [e for e in api.logs if e.request_id == rid]
    assert batch and len({e.event_id for e in batch}) == len(batch)
    assert all(e.success is success and e.operator_id == 33 for e in batch)
    wire = " ".join(e.model_dump_json() for e in batch)
    for secret in (
        *private,
        api.admin["Cookie"].split("=", 1)[1],
        api.admin["X-CSRF-Token"],
        "fixture-hash",
        "$argon2",
    ):
        assert secret not in wire
    assert not any(
        "operation_logs" in q.lower()
        and q.lower().lstrip().startswith(("insert", "update", "delete"))
        for q, _ in api.calls
    )
    return batch


async def deliver(message, rabbit):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "USERPROFILE", "COMSPEC", "PATHEXT"}
    }
    env.update(
        PR_BROKER_HOST="127.0.0.1", PR_BROKER_PORT=rabbit.port, PR_BROKER_PASSWORD=rabbit.password
    )
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-B", "-c", SEND],
        input=message.model_dump_json(),
        text=True,
        env=env,
        check=True,
        timeout=40,
    )


@contextmanager
def observe(api):
    trace = []
    engine = api.db.sync_engine
    publisher = api.app.state.operation_publisher
    original = publisher.submit

    def submit(message):
        trace.append(message.success)
        original(message)

    def commit(conn):
        trace.append("commit")

    def rollback(conn):
        trace.append("rollback")

    publisher.submit = submit
    event.listen(engine, "commit", commit)
    event.listen(engine, "rollback", rollback)
    try:
        yield trace
    finally:
        publisher.submit = original
        event.remove(engine, "commit", commit)
        event.remove(engine, "rollback", rollback)


@contextmanager
def lose_ack(api, monkeypatch):
    dialect = api.db.sync_engine.dialect
    commit = dialect.do_commit
    warning = Mock()

    def lost(connection):
        commit(connection)
        raise SQLAlchemyError("ack-lost")

    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", lost)
        patch.setattr(logger, "warning", warning)
        patch.setattr(logger, "error", warning)
        yield warning
    assert not api.logs and warning.called


async def race(api, first, second):
    locked, release = asyncio.Event(), asyncio.Event()

    def pause(conn, cursor, sql, params, ctx, many):
        if not locked.is_set() and "for update" in sql.lower():
            locked.set()
            await_only(asyncio.wait_for(release.wait(), 15))

    engine = api.db.sync_engine
    event.listen(engine, "after_cursor_execute", pause)
    api.calls.clear()
    a = asyncio.create_task(first())
    signal = asyncio.create_task(locked.wait())
    tasks = [a, signal]
    try:
        await asyncio.wait(tasks, timeout=10, return_when=asyncio.FIRST_COMPLETED)
        if a.done():
            pytest.fail(f"First request finished before lock: HTTP {(await a).status_code}")
        assert locked.is_set()
        b = asyncio.create_task(second())
        tasks.append(b)
        await waiting(api, b)
        assert locks(api)[0] == locks(api)[1]
        release.set()
        result = await asyncio.wait_for(asyncio.gather(a, b), 15)
        await check_lock(api, [33])
        return result
    finally:
        release.set()
        await cancel(*tasks)
        event.remove(engine, "after_cursor_execute", pause)
