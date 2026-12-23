"""Isolated HTTP business checks. No external queue or shared storage."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from kombu import Producer
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.util import await_only

from app.modules.ods import dispatch_service
from tests.integration.ods.ods_samples import xlsx
from tests.integration.rbac.test_access_http import body, grant
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_admin_locking import cancel, waiting

ODS = "ods.view"
RECORD = "ods.view_records"
UPLOAD = "ods.upload"
REPROCESS = "ods.reprocess"
VOID = "ods.void"
BATCH = "/ods/import-batches"
MARK = "SYNTH_PRIVATE"
BOOK = xlsx(MARK)


@pytest_asyncio.fixture
async def business(api, tmp_path, monkeypatch):
    cfg = api.app.state.settings
    api.root = tmp_path / "originals"
    api.root.mkdir()
    api.app.state.settings = cfg.model_copy(
        update={"ods_storage_root": api.root, "ods_dispatch_enabled": True}
    )
    api.deliver = AsyncMock()
    monkeypatch.setattr(dispatch_service, "deliver", api.deliver)
    blocked = Mock(side_effect=AssertionError("No broker access"))
    monkeypatch.setattr(Producer, "publish", blocked)
    yield api
    blocked.assert_not_called()


async def allow(api, *codes):
    await api.write("DELETE FROM role_permissions")
    if codes:
        await grant(api, 10, *codes)
    api.calls.clear()


def denied(api, response, table="raw_"):
    body(response, 403, "AUTH_FORBIDDEN")
    assert not any(table in sql.lower() for sql, _ in api.calls)
    assert not any(e.request_id == response.headers["x-request-id"] and e.success for e in api.logs)


def sent(api, response, action, actor=11):
    [event] = [e for e in api.logs if e.request_id == response.headers["x-request-id"]]
    assert event.action == action and event.operator_id == actor and event.success
    assert MARK not in event.model_dump_json()
    assert not any(
        "operation_logs" in q.lower() and q.lstrip().lower().startswith("insert")
        for q, _ in api.calls
    )


async def upload(api, headers, key="test", book=BOOK):
    return await api.client.post(
        BATCH,
        headers=headers | {"Idempotency-Key": key},
        data={"institution_id": "1", "batch_name": MARK, "remark": MARK},
        files={"files": (MARK + ".xlsx", book)},
    )


async def admitted(api):
    res = await upload(api, api.admin)
    receipt = body(res, 202)
    [file] = receipt["files"]
    assert file["result"] == "ACCEPTED"
    api.deliver.assert_awaited_once()
    api.deliver.reset_mock()
    return tuple(map(int, (receipt["batch_id"], file["file_id"], file["task_id"])))


async def inventory(api):
    tables = (
        "raw_import_batch",
        "raw_file",
        "raw_import_task",
        "raw_file_sheet",
        "raw_data_record",
        "raw_import_error",
    )
    db = [await rows(api, f"SELECT * FROM {t} ORDER BY id") for t in tables]
    return db, {p.relative_to(api.root): p.read_bytes() for p in api.root.rglob("*") if p.is_file()}


async def revoke_while_waiting(api, call, code):
    # The initial plain read sees the old grant. Hold its actor until the request
    # actually blocks on MySQL, then atomically commit the revocation.
    async with api.db.begin() as db:
        await db.execute(text("SELECT id FROM admin_users WHERE id=11 FOR UPDATE"))
        result = await db.execute(
            text("DELETE FROM role_permissions WHERE role_id=10 AND permission_code=:code"),
            {"code": code},
        )
        assert result.rowcount == 1
        api.calls.clear()
        task = asyncio.create_task(call())
        try:
            await waiting(api, task)
            assert not task.done()
        except BaseException:
            await cancel(task)
            raise
    response = await asyncio.wait_for(task, 10)
    body(response, 403, "AUTH_FORBIDDEN")
    assert not any(e.request_id == response.headers["x-request-id"] and e.success for e in api.logs)


async def locked_through_write(api, call, statement, code):
    """Pause after DML, prove the exact grant rows cannot be exclusively locked."""
    reached, release = asyncio.Event(), asyncio.Event()

    def pause(conn, cursor, sql, params, ctx, many):
        if not reached.is_set() and sql.lower().replace(chr(96), "").strip().startswith(statement):
            reached.set()
            await_only(asyncio.wait_for(release.wait(), 15))

    engine = api.db.sync_engine
    event.listen(engine, "after_cursor_execute", pause)
    task = asyncio.create_task(call())
    signal = asyncio.create_task(reached.wait())
    try:
        await asyncio.wait([task, signal], timeout=10, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            pytest.fail(f"Write did not reach DML: {(await task).status_code}")
        assert reached.is_set()
        async with api.db.connect() as db:
            for table, where in [
                ("user_departments", "user_id=11 AND department_id=1"),
                ("departments", "id=1"),
                ("roles", "id=10"),
                ("user_roles", "user_id=11 AND department_id=1 AND role_id=10"),
                ("role_permissions", "role_id=10 AND permission_code=:code"),
            ]:
                stmt = text(f"SELECT 1 FROM {table} WHERE {where} FOR UPDATE NOWAIT")
                with pytest.raises(OperationalError) as error:
                    await db.execute(stmt, {"code": code})
                assert error.value.orig.args[0] == 3572

        async def revoke():
            async with api.db.begin() as db:
                changed = await db.execute(
                    text("DELETE FROM role_permissions WHERE role_id=10 AND permission_code=:code"),
                    {"code": code},
                )
                assert changed.rowcount == 1

        removal = asyncio.create_task(revoke())
        try:
            async with asyncio.timeout(6):
                while not removal.done():
                    if any(
                        (row["Info"] or "").lower().startswith("delete from role_permissions")
                        for row in await rows(api, "SHOW FULL PROCESSLIST")
                    ):
                        break
                    await asyncio.sleep(0.02)
                assert not removal.done()
            release.set()
            response, _ = await asyncio.wait_for(asyncio.gather(task, removal), 12)
            return response
        finally:
            await cancel(removal)
    finally:
        release.set()
        await cancel(task, signal)
        event.remove(engine, "after_cursor_execute", pause)
