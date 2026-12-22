"""Isolated 4B actors and independent durable-state observations."""

import asyncio
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from queue import Empty

import pytest
from ods_broker import TASK, worker
from ods_workbooks import workbook
from test_ods_intake import BATCH, ROOT, result
from test_ods_recovery import change, rows, run_scan, status
from test_ods_worker import expect_counts, markers, wait_for

TABLES = (
    "raw_import_batch",
    "raw_file",
    "raw_import_task",
    "raw_file_sheet",
    "raw_data_record",
    "raw_import_error",
)


def barrier(stack, mode):
    root = stack.work / mode
    root.mkdir()
    shutil.copyfile(Path(__file__).with_name("ods_interrupt_hook.py"), root / "sitecustomize.py")
    return root, {
        "TEST_BARRIER": str(root),
        "PYTHONPATH": os.pathsep.join(map(str, (root, stack.work))),
    }


@contextmanager
def paused(stack, mode):
    root, settings = barrier(stack, mode)
    previous = stack.env
    stack.env = previous | settings
    try:
        with worker(stack):
            stack.env = previous
            assert (root / "installed").exists()
            yield root
            assert not (root / "timeout").exists()
    finally:
        stack.env = previous


async def admit(api, raw=None, **kwargs):
    receipt = result(await api.upload(("private-marker.xlsx", raw or workbook()), **kwargs), 202)
    (entry,) = receipt["files"]
    return entry


async def rescan(api, entry, uid=2, headers=None):
    return await api.c.post(
        ROOT + "/files/" + entry["file_id"] + "/rescan",
        headers=api.auth[uid] if headers is None else headers,
    )


async def scan(stack):
    return await run_scan(stack, "--once")


async def expire(api, tid):
    await change(
        api,
        """UPDATE raw_import_task SET lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND
                  WHERE id=:id AND status=1""",
        id=int(tid),
    )


async def lease(api, tid):
    ((deadline, remaining, started, active, fid),) = await rows(
        api,
        """SELECT lease_expires_at,
        TIMESTAMPDIFF(SECOND,UTC_TIMESTAMP(6),lease_expires_at),started_at,active_file_id,file_id
        FROM raw_import_task WHERE status=1 AND id=:id""",
        id=int(tid),
    )
    assert started and active == fid
    assert deadline and 165 <= remaining <= 180, "claimed task needs a 180s execution lease"
    return deadline


async def snapshot(api):
    return [await rows(api, f"SELECT * FROM {table} ORDER BY id") for table in TABLES]


async def existing(api, entry):
    fid = int(entry["file_id"])
    return [
        set(await rows(api, f"SELECT {cols} FROM {table} WHERE file_id=:fid", fid=fid))
        for table, cols in (
            ("raw_file_sheet", "id,sheet_no,sheet_name,sheet_type,headers,header_merges"),
            ("raw_data_record", "id,sheet_id,row_no,task_id,raw_data,cell_meta"),
            ("raw_import_error", "id,sheet_id,row_no,column_no,task_id,severity,error_code"),
        )
    ]


async def retained(api, entry, old):
    current = await existing(api, entry)
    original_warnings = {r[0] for r in old[2] if r[5] == 2}
    warnings = await rows(
        api,
        """SELECT id,status,resolved_at,resolved_task_id
            FROM raw_import_error WHERE file_id=:fid AND severity=2""",
        fid=int(entry["file_id"]),
    )
    assert original_warnings <= {w.id for w in warnings}
    assert all(w[1:] == (0, None, None) for w in warnings)
    assert not await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error
        WHERE file_id=:fid AND severity=2 GROUP BY sheet_id,row_no,column_no,error_code
        HAVING COUNT(*)>1""",
        fid=int(entry["file_id"]),
    )
    for before, after in zip(old, current, strict=True):
        assert before <= after, "existing identities, original values or metadata changed"


async def normalized(api, entry):
    # Compare two uploads of identical bytes by physical location, ignoring generated IDs.
    return [
        await rows(api, sql, fid=int(entry["file_id"]))
        for sql in (
            """SELECT sheet_no,sheet_name,sheet_type,data_domain,headers,header_merges,
        status,scan_complete,total_rows,success_rows,failed_rows
        FROM raw_file_sheet WHERE file_id=:fid ORDER BY sheet_no""",
            """SELECT s.sheet_no,r.row_no,r.raw_data,r.cell_meta FROM raw_data_record r
        JOIN raw_file_sheet s ON s.id=r.sheet_id WHERE r.file_id=:fid ORDER BY 1,2""",
            """SELECT s.sheet_no,e.row_no,e.column_no,e.severity,e.error_level,e.error_stage,
        e.error_code FROM raw_import_error e LEFT JOIN raw_file_sheet s ON s.id=e.sheet_id
        WHERE e.file_id=:fid AND e.status=0 ORDER BY 1,2,3,4,5,6,7""",
        )
    ]


async def finished(api, entry, expected=2, count=4):
    data = await wait_for(api, entry)
    file = result(await api.get("/files/" + entry["file_id"]))
    batch = result(await api.get(BATCH + "/" + file["batch_id"]))
    for item in (data, file, batch):
        expect_counts(item, expected, count, count, 0)
    assert data["scan_complete"] and file["scan_complete"] and data["finished_at"]
    assert data["progress_percent"] == 100
    assert (
        await rows(
            api,
            """SELECT active_file_id,lease_expires_at,next_dispatch_at
                      FROM raw_import_task WHERE file_id=:fid AND status>=2
                      AND (active_file_id IS NOT NULL OR lease_expires_at IS NOT NULL
                      OR next_dispatch_at IS NOT NULL)""",
            fid=int(entry["file_id"]),
        )
        == []
    )
    return data


def queued(stack, tid):
    # Basic.get only. SimpleQueue.get(timeout=...) registers a persistent consumer.
    until = time.monotonic() + 5
    while True:
        try:
            msg = stack.queue.get_nowait()
            break
        except Empty:
            if time.monotonic() >= until:
                pytest.fail("no isolated task message")
            time.sleep(0.05)
    assert msg.headers["task"] == TASK and msg.payload[:2] == [[str(tid)], {}]
    assert msg.properties["delivery_mode"] == 2
    wire = str((msg.headers, msg.properties, msg.body))
    for marker in (
        "private-marker",
        "001234",
        ".xlsx",
        stack.env["MYSQL_PASSWORD"],
        stack.env["PR_BROKER_PASSWORD"],
    ):
        if marker in wire:
            pytest.fail("sensitive data in task message")
    return msg


async def child(api, stack, entry, actor=None):
    tid = int(entry["task_id"])
    old = await status(api, str(tid))
    assert old["status"] in (3, 4) and old["finished_at"], "interrupted task not terminated"
    if old["started_at"]:
        assert old["total_rows"] is None and old["progress_percent"] is None
    jobs = await rows(
        api,
        """SELECT id,task_type,status,triggered_by,active_file_id,
                dispatch_attempts,last_confirmed_at,celery_task_id FROM raw_import_task
                WHERE parent_task_id=:tid""",
        tid=tid,
    )
    assert len(jobs) == 1, "exactly one direct continuation required"
    job = jobs[0]
    assert job[1:5] == (2, 0, actor, int(entry["file_id"]))
    assert job.dispatch_attempts == 1 and job.last_confirmed_at, "missing initial dispatch"
    ((attempts, ack, next_at),) = await rows(
        api,
        """SELECT dispatch_attempts,last_confirmed_at,
                next_dispatch_at FROM raw_import_task WHERE id=:id""",
        id=job.id,
    )
    assert attempts == 1 and ack and next_at
    message = queued(stack, job.id)
    assert message.headers["id"] == job.celery_task_id and stack.queue.qsize() == 0
    message.reject(requeue=True)
    new = dict(entry, task_id=str(job.id))
    current = await status(api, new["task_id"])
    assert current["parent_task_id"] == str(tid) and current["task_type"] == 2
    assert current["status"] == 0 and current["processed_rows"] == 0
    return new


async def race(api, stack, entry, *, refresh=False):
    # Require two outstanding nonlocking reads before letting either scanner lock.
    gates = [barrier(stack, "reader-" + str(i)) for i in range(2)]
    scans = [asyncio.create_task(run_scan(stack, "--once", env=env)) for _, env in gates]
    try:
        for root, _ in gates:
            for _ in range(200):
                if (root / "seen").exists():
                    break
                if all(p.done() for p in scans):
                    break
                await asyncio.sleep(0.05)
            if not (root / "seen").exists():
                assert (root / "installed").exists()
                pytest.fail("no nonlocking expired execution read")
        if refresh:
            await change(
                api,
                """UPDATE raw_import_task SET
                lease_expires_at=UTC_TIMESTAMP(6)+INTERVAL 180 SECOND
                WHERE id=:id AND status=1""",
                id=int(entry["task_id"]),
            )
    finally:
        for root, _ in gates:
            (root / "release").touch()
        await asyncio.gather(*scans)


async def wait_gate(stack, root):
    await markers(stack, root.name + "/seen")


async def totals_from_detail(api, entry, expected, business):
    fid = int(entry["file_id"])
    sheets = await rows(
        api,
        """SELECT sheet_type,total_rows,success_rows,failed_rows,
        (SELECT COUNT(*) FROM raw_data_record r WHERE r.sheet_id=s.id) AS stored_rows,
        (SELECT COUNT(*) FROM raw_import_error e WHERE e.sheet_id=s.id
          AND e.severity=1 AND e.error_level=3 AND e.status=0) AS failed
        FROM raw_file_sheet s WHERE file_id=:fid""",
        fid=fid,
    )
    assert len(sheets) == 2
    assert not await rows(
        api,
        """SELECT id FROM raw_import_error WHERE file_id=:fid
        AND severity=1 AND error_level=3 AND status=0""",
        fid=fid,
    )
    for sheet in sheets:
        assert sheet[1:4] == (sheet.stored_rows, sheet.stored_rows, 0) and sheet.failed == 0
        assert sheet.stored_rows == (business if sheet.sheet_type == "BUSINESS" else 10)
    file = result(await api.get("/files/" + entry["file_id"]))
    batch = result(await api.get(BATCH + "/" + file["batch_id"]))
    for record in (file, batch):
        expect_counts(record, expected, business, business, 0)
    assert await rows(api, "SELECT COUNT(*) FROM raw_data_record WHERE file_id=:fid", fid=fid) == [
        (business + 10,)
    ]
