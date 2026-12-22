"""4C fixtures: keep the original signed uploads, isolated SQL and broker guards."""

import asyncio
import time
from contextlib import asynccontextmanager

import pytest
from ods_broker import worker
from ods_interruption import admit, queued
from ods_workbooks import workbook
from sqlalchemy import text
from test_ods_intake import BATCH, ROOT, result
from test_ods_recovery import rows, status
from test_ods_worker import expect_counts, markers


async def post(api, entry, *, action="retry-failed-rows", expected=None, headers=None):
    params = {} if expected is None else {"expected_latest_task_id": expected}
    return await api.c.post(
        ROOT + "/files/" + entry["file_id"] + "/" + action,
        params=params,
        headers=api.auth[2] if headers is None else headers,
    )


async def accept(api, stack, entry, count, *, version=True):
    response = await post(api, entry, expected=entry["task_id"] if version else None)
    print("retry HTTP", response.status_code, "targets", count)
    job = result(response, 202)
    assert job["file_id"] == entry["file_id"] and job["task_type"] == 1
    assert job["id"] != entry["task_id"] and job["parent_task_id"] == entry["task_id"]
    expect_counts(job, 0, count, 0, 0)
    assert job["processed_rows"] == 0
    logs = [e for e in api.events if e.request_id == response.headers["x-request-id"]]
    assert len(logs) == 1 and logs[0].success and logs[0].operator_id == 2
    assert logs[0].action == "ods.retry_failed_rows" and "private-marker" not in str(logs)
    await pending(api, stack, entry, job["id"], count, 2)
    return dict(entry, task_id=job["id"])


async def pending(api, stack, parent, tid, count, actor):
    (saved,) = await rows(
        api,
        """SELECT file_id,task_type,status,parent_task_id,triggered_by,
        active_file_id,total_rows,celery_task_id,dispatch_attempts,last_confirmed_at
        FROM raw_import_task WHERE id=:tid""",
        tid=int(tid),
    )
    fid = int(parent["file_id"])
    assert saved[:7] == (fid, 1, 0, int(parent["task_id"]), actor, fid, count)
    assert saved.dispatch_attempts == 1 and saved.last_confirmed_at
    msg = queued(stack, tid)
    assert msg.headers["id"] == saved.celery_task_id and stack.queue.qsize() == 0
    msg.reject(requeue=True)


async def done(api, stack, entry, *, seconds=90):
    deadline = time.monotonic() + seconds
    tid = entry["task_id"]
    while time.monotonic() < deadline:
        task = await status(api, tid)
        if task["status"] >= 2:
            await markers(stack, f"finished-{tid}-SUCCESS-*")
            return task
        await asyncio.sleep(0.4)
    pytest.fail("Worker did not finish the isolated task")


async def totals(api, entry, state, total, bad):
    file = result(await api.get("/files/" + entry["file_id"]))
    batch = result(await api.get(BATCH + "/" + file["batch_id"]))
    sheets = result(await api.get("/files/" + entry["file_id"] + "/sheets"))["items"]
    (sheet,) = [s for s in sheets if s["sheet_type"] == "BUSINESS"]
    for row in (file, batch, sheet):
        expect_counts(row, state, total, total - bad, bad)
    assert file["scan_complete"] and sheet["scan_complete"]
    summary = result(await api.get("/summary"))
    assert (summary["total_rows"], summary["success_rows"], summary["failed_rows"]) == (
        total,
        total - bad,
        bad,
    )
    return sheet["id"]


@asynccontextmanager
async def reject(engine, positions, *, prefix="001234"):
    assert engine.url.host == "127.0.0.1" and engine.url.database.startswith("test_")
    assert prefix in ("001234", "P", "D9") and positions
    assert all(type(n) is int and n > 0 for n in positions)
    numbers = ",".join(map(str, sorted(positions)))
    async with engine.begin() as db:
        assert await db.scalar(text("SELECT DATABASE()")) == engine.url.database
        await db.execute(
            text(f"""ALTER TABLE raw_data_record ADD CONSTRAINT retry_fault
          CHECK (row_no NOT IN ({numbers}) OR
          LEFT(JSON_UNQUOTE(JSON_EXTRACT(raw_data,'$[0]')),{len(prefix)})<>'{prefix}')""")
        )
    try:
        yield
    finally:
        async with engine.begin() as db:
            await db.execute(text("ALTER TABLE raw_data_record DROP CHECK retry_fault"))


async def initial(api, stack, positions=(6,), *, extra=0, raw=None):
    async with reject(api.db, positions):
        with worker(stack):
            entry = await admit(api, raw or workbook(extra=extra))
            task = await done(api, stack, entry)
    expect_counts(task, 3, 4 + extra, 4 + extra - len(positions), len(positions))
    assert task["scan_complete"]
    assert await rows(
        api,
        """SELECT open_row_no FROM raw_import_error
        WHERE open_row_no IS NOT NULL ORDER BY open_row_no""",
    ) == [(n,) for n in sorted(positions)]
    return entry
