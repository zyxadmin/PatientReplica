"""5A: independent batch scope, one transaction, and stale dispatch protection."""

import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import queued, scan, snapshot
from ods_retry import done
from ods_void import (
    ACTIONS,
    FILE,
    check_file,
    complete,
    history,
    originals,
    recorded,
    submitted,
    unchanged,
    void,
)
from ods_workbooks import workbook
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from test_ods_intake import BATCH, audit_failure, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import change, rows
from test_ods_recovery import private_broker as private_broker

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def protected_batch(api, bid, fid):
    return (
        await rows(api, "SELECT * FROM raw_import_batch WHERE id=:id", id=int(bid)),
        await rows(api, "SELECT * FROM raw_file WHERE id=:id", id=int(fid)),
        await rows(api, "SELECT * FROM raw_import_task WHERE file_id=:id ORDER BY id", id=int(fid)),
        result(await api.get(BATCH + "/" + bid)),
        result(await api.get(FILE + "/" + fid)),
    )


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_other_batch_stays_active(api, transport, kind):
    _, target = await submitted(api)
    control = ("control.xlsx", workbook(extra=3))
    other = result(await api.upload(control, key="other-batch"), 202)
    assert other["batch_id"] != target["batch_id"]
    (entry,) = other["files"]
    with worker(transport):
        for item in [*target["files"], entry]:
            assert (await done(api, transport, item))["status"] == 2
    bid, fid = other["batch_id"], entry["file_id"]
    before = await protected_batch(api, bid, fid)
    assert before[3]["file_count"] == 1 and before[3]["success_rows"] == 7
    assert before[1][0].active_hash == before[1][0].file_hash and before[1][0].voided_at is None
    assert len(before[2]) == 1 and before[2][0].status == 2
    all_history = await history(api)
    a, b = target["files"]
    response = await void(api, kind, a["file_id"] if kind == FILE else target["batch_id"])
    result(response)
    recorded(api, response, kind)
    await check_file(api, a["file_id"])
    remaining = kind == FILE
    if remaining:
        assert result(await api.get(FILE + "/" + b["file_id"]))["voided_at"] is None
    else:
        await check_file(api, b["file_id"])
    assert await protected_batch(api, bid, fid) == before
    assert await history(api) == all_history
    current = result(await api.get(BATCH + "/" + target["batch_id"]))
    assert (current["status"], current["file_count"], current["success_rows"]) == (
        (2, 1, 5) if remaining else (6, 0, 0)
    )
    summary = result(await api.get("/summary"))
    count = 2 if remaining else 1
    total = 12 if remaining else 7
    ((warnings,),) = await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error WHERE severity=2
        AND status=0 AND file_id IN (:control,:other)""",
        control=int(fid),
        other=int(b["file_id"]) if remaining else int(fid),
    )
    assert {k: v for k, v in summary.items() if k != "updated_at"} == dict(
        institution_count=1,
        batch_count=count,
        file_count=count,
        business_sheet_count=count,
        total_rows=total,
        success_rows=total,
        failed_rows=0,
        waiting_task_count=0,
        running_task_count=0,
        warning_count=warnings,
    )
    duplicate = result(await api.upload(control, key="duplicate-control"), 409)
    assert duplicate["code"] == "ODS_FILE_DUPLICATE"
    (kept,) = duplicate["files"]
    assert kept["existing_file_id"] == fid and kept["existing_batch_id"] == bid
    assert await protected_batch(api, bid, fid) == before and await history(api) == all_history
    assert transport.queue.qsize() == 0


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_rollback_after_both_updates(api, transport, kind):
    _, receipt = await complete(api, transport)
    key = receipt["batch_id"] if kind == BATCH else receipt["files"][0]["file_id"]
    before = await unchanged(api, transport)
    writes = {}
    fault = []

    def abort(conn, cursor, sql, params, context, many):
        sql = " ".join(sql.lower().replace("`", "").split())
        if sql.startswith("update raw_file set") and "voided_at" in sql:
            table = "file"
        elif sql.startswith("update raw_import_batch set") and "file_count" in sql:
            table = "batch"
        else:
            return
        assert cursor.rowcount > 0
        writes.setdefault(table, []).append(conn.get_transaction())
        if len(writes) == 2:
            fault.append(True)
            raise SQLAlchemyError("private-marker")

    event.listen(api.db.sync_engine, "after_cursor_execute", abort)
    try:
        response = await void(api, kind, key)
    finally:
        event.remove(api.db.sync_engine, "after_cursor_execute", abort)
    assert fault == [True], f"expected both updates before HTTP {response.status_code}"
    tx = writes["file"][0]
    assert tx is not None and all(item is tx for group in writes.values() for item in group)
    assert result(response, 503)["code"] == "ODS_UNAVAILABLE"
    before[2].append(audit_failure(api, response, ACTIONS[kind]))
    assert before == await unchanged(api, transport)


async def test_due_void_does_not_reserve_or_send(api, transport):
    assert api.db.url.host == "127.0.0.1" and api.db.url.database.startswith("test_")
    _, receipt = await submitted(api)
    retired, active = receipt["files"]
    for entry in (retired, active):
        queued(transport, entry["task_id"]).ack()
        await change(
            api,
            """UPDATE raw_import_task SET last_confirmed_at=NULL,
            next_dispatch_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND
            WHERE id=:id AND status=0 AND dispatch_attempts=1 AND last_confirmed_at IS NOT NULL""",
            id=int(entry["task_id"]),
        )
    # Synthetic inconsistent state only in this test database. The other file is eligible.
    await change(
        api,
        """UPDATE raw_file SET voided_at=UTC_TIMESTAMP(6),voided_by=2,
                 void_reason='private-marker' WHERE id=:id AND status=0 AND voided_at IS NULL""",
        id=int(retired["file_id"]),
    )
    assert await rows(
        api,
        """SELECT f.voided_at IS NULL,t.id FROM raw_file f JOIN raw_import_task t
        ON f.id=t.file_id AND f.id=t.active_file_id WHERE t.task_type=0 AND f.status=0
        AND t.status=0 AND t.dispatch_attempts=1 AND t.last_confirmed_at IS NULL
        AND t.next_dispatch_at<UTC_TIMESTAMP(6) ORDER BY t.id""",
    ) == [(0, int(retired["task_id"])), (1, int(active["task_id"]))]
    assert transport.queue.qsize() == 0
    before = await snapshot(api)
    files = originals(api)
    logs = list(api.events)
    await scan(transport)
    assert transport.queue.qsize() == 1
    queued(transport, active["task_id"]).ack()
    after = await snapshot(api)
    assert before[:2] == after[:2] and before[3:] == after[3:]
    assert len(before[2]) == len(after[2]) == 2
    first, second = after[2]
    assert first.id == int(retired["task_id"]) and first == before[2][0]
    assert second.id == int(active["task_id"]) and second.dispatch_attempts == 2
    assert second.last_confirmed_at and second.status == 0
    await scan(transport)
    assert after == await snapshot(api) and transport.queue.qsize() == 0
    assert originals(api) == files and api.events == logs
