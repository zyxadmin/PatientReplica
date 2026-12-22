"""Probe downstream boundaries independently of an unimplemented takeover or HTTP route."""

import asyncio
import os
from uuid import uuid4

import pytest
from ods_broker import QUEUE, TASK, worker
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_interruption import (
    admit,
    child,
    existing,
    expire,
    finished,
    lease,
    normalized,
    paused,
    queued,
    rescan,
    retained,
    scan,
    snapshot,
    totals_from_detail,
    wait_gate,
)
from ods_workbooks import workbook
from sqlalchemy import text
from test_ods_intake import BATCH, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import change, rows, run_scan, status
from test_ods_recovery import private_broker as private_broker
from test_ods_worker import expect_counts, markers

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def seed(api, entry):
    # Fixture only: predecessor died after the first business commit. Keep actual row IDs.
    tid = int(entry["task_id"])
    mid = uuid4().hex
    async with api.db.begin() as db:
        changed = await db.execute(
            text("""UPDATE raw_import_task SET status=3,
            finished_at=UTC_TIMESTAMP(6),current_sheet_name=NULL,lease_expires_at=NULL
            WHERE id=:tid AND status=1 AND success_rows=2"""),
            dict(tid=tid),
        )
        assert changed.rowcount == 1
        await db.execute(text("""UPDATE raw_file SET status=0,total_rows=2,success_rows=2"""))
        job = await db.execute(
            text("""INSERT INTO raw_import_task
            (file_id,task_type,parent_task_id,celery_task_id,next_dispatch_at)
            SELECT file_id,2,id,:mid,UTC_TIMESTAMP(6) FROM raw_import_task WHERE id=:tid"""),
            dict(mid=mid, tid=tid),
        )
        return dict(entry, task_id=str(job.lastrowid)), mid


async def interrupted(api, stack, raw):
    with paused(stack, "after-block") as root:
        entry = await admit(api, raw)
        await wait_gate(stack, root)
    queued(stack, entry["task_id"]).ack()
    assert len((await existing(api, entry))[1]) == 12
    return entry


async def test_due_type_two_without_api(api, transport):
    entry = await interrupted(api, transport, workbook())
    new, _ = await seed(api, entry)
    await scan(transport)
    assert transport.queue.qsize() == 1, "committed type-2 continuation skipped by dispatcher"
    assert await child(api, transport, entry) == new


async def test_type_two_consumer_without_dispatcher(api, transport):
    raw = workbook()
    entry = await interrupted(api, transport, raw)
    old = await existing(api, entry)
    new, mid = await seed(api, entry)
    await change(
        api,
        """UPDATE raw_import_task SET dispatch_attempts=1,
        last_confirmed_at=UTC_TIMESTAMP(6),next_dispatch_at=UTC_TIMESTAMP(6)+INTERVAL 5 MINUTE
        WHERE task_type=2""",
    )
    with worker(transport):
        for _ in range(2):
            transport.client.send_task(
                TASK, args=[new["task_id"]], task_id=mid, queue=QUEUE, ignore_result=True
            )
        await markers(transport, f"finished-{new['task_id']}-*", 2)
        task = await status(api, new["task_id"])
        assert task["status"] == 2, "real Worker consumed but did not complete type 2"
        await finished(api, new)
        reference = await admit(api, raw, org="2", key="reference")
        await finished(api, reference)
    await retained(api, entry, old)
    assert await normalized(api, new) == await normalized(api, reference)


@pytest.mark.parametrize("point", ["prescan", "after-block", "late-error", "after-last"])
async def test_lost_ownership_without_scanner(api, transport, point):
    with paused(transport, point) as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        await change(
            api,
            """UPDATE raw_import_task SET finished_at=UTC_TIMESTAMP(6),
            status=4,lease_expires_at=NULL WHERE status=1""",
        )
        before = await snapshot(api)
        (root / "release").touch()
        await markers(transport, f"finished-{entry['task_id']}-*")
        after = await snapshot(api)
        print(
            "former owner",
            point,
            "tasks before/after",
            before[2][0].status,
            after[2][0].status,
            "records",
            len(before[4]),
            len(after[4]),
            "issues",
            len(before[5]),
            len(after[5]),
        )
        if before != after:
            pytest.fail("previous owner wrote after permanent termination")


async def test_takeover_rollback_and_disabled(api, transport):
    entry = await interrupted(api, transport, workbook())
    await expire(api, entry["task_id"])
    before = await snapshot(api)
    await run_scan(transport, "--once", env={"ODS_DISPATCH_ENABLED": "false"})
    assert await snapshot(api) == before and transport.queue.qsize() == 0
    async with api.db.begin() as db:
        await db.execute(
            text("""ALTER TABLE raw_import_task ADD CONSTRAINT reject_child
                            CHECK (task_type<>2)""")
        )
    try:
        await run_scan(transport, "--once", expected=1)
        assert await snapshot(api) == before and transport.queue.qsize() == 0
    finally:
        async with api.db.begin() as db:
            await db.execute(text("ALTER TABLE raw_import_task DROP CHECK reject_child"))
    await scan(transport)
    await child(api, transport, entry)


@pytest.mark.parametrize("expired", [False, True])
async def test_lease_during_unfinished_read(api, transport, expired):
    with paused(transport, "digest") as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        tid = entry["task_id"]
        await lease(api, tid)
        if expired:
            await expire(api, tid)
            old = await snapshot(api)
            await asyncio.sleep(36)
            assert await snapshot(api) == old, "late heartbeat revived an expired task"
            await scan(transport)
            await child(api, transport, entry)
        else:
            await scan(transport)
            assert await rows(api, "SELECT status FROM raw_import_task") == [(1,)]
            assert transport.queue.qsize() == 0
            (root / "release").touch()
            await finished(api, entry)


async def test_same_batch_other_file_during_takeover(api, transport):
    receipt = result(
        await api.upload(("first.xlsx", workbook()), ("second.xlsx", workbook(mac=True))), 202
    )
    first, other = receipt["files"]
    a = queued(transport, first["task_id"])
    b = queued(transport, other["task_id"])
    with paused(transport, "after-block") as root:
        a.reject(requeue=True)
        await wait_gate(transport, root)
        await expire(api, first["task_id"])
        await scan(transport)
        new = await child(api, transport, first)
        message = queued(transport, new["task_id"])
        with paused(transport, "prescan") as second:
            b.reject(requeue=True)
            await wait_gate(transport, second)
            with worker(transport):
                message.reject(requeue=True)
                await markers(transport, f"finished-{new['task_id']}-SUCCESS-*")
                expect_counts(await status(api, new["task_id"]), 2, 4, 4, 0)
                batch = result(await api.get(BATCH + "/" + receipt["batch_id"]))
                assert batch["status"] == 1 and batch["success_rows"] == 4
                (second / "release").touch()
                await markers(transport, f"finished-{other['task_id']}-SUCCESS-*")
        batch = result(await api.get(BATCH + "/" + receipt["batch_id"]))
        expect_counts(batch, 2, 8, 8, 0)
        assert await rows(api, "SELECT COUNT(*) FROM raw_data_record") == [(28,)]
        before = await snapshot(api)
        (root / "release").touch()
        await markers(transport, f"finished-{first['task_id']}-*")
        assert await snapshot(api) == before


@pytest.mark.parametrize("action", ["exhaust", "timeout"])
async def test_type_two_waiting_limits(api, transport, action):
    entry = await interrupted(api, transport, workbook())
    new, mid = await seed(api, entry)
    if action == "exhaust":
        await change(api, "UPDATE raw_import_task SET dispatch_attempts=10 WHERE task_type=2")
    else:
        await change(
            api,
            """UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 25 HOUR
            WHERE task_type=2""",
        )
    old = await existing(api, entry)
    await scan(transport)
    task = await status(api, new["task_id"])
    assert task["status"] == 4 and task["finished_at"] and task["started_at"] is None
    assert task["dispatch_error_code"] == (
        "WAITING_TIMEOUT" if action == "timeout" else "DISPATCH_EXHAUSTED"
    )
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]
    assert task["next_dispatch_at"] is None and task["processed_rows"] == 0
    assert await rows(
        api,
        """SELECT active_file_id,next_dispatch_at,lease_expires_at,
        dispatch_attempts FROM raw_import_task WHERE task_type=2""",
    ) == [(None, None, None, 10 if action == "exhaust" else 0)]
    await totals_from_detail(api, entry, 3, 2)
    terminal = await snapshot(api)
    with worker(transport):
        transport.client.send_task(
            TASK, args=[new["task_id"]], task_id=mid, queue=QUEUE, ignore_result=True
        )
        await markers(transport, f"finished-{new['task_id']}-SUCCESS-*")
    await scan(transport)
    if await snapshot(api) != terminal:
        pytest.fail("late type 2 delivery changed terminal state")
    assert transport.queue.qsize() == 0
    await retained(api, entry, old)


@pytest.mark.parametrize("actor", [None, 2])
async def test_type_two_loses_execution_right(api, transport, actor):
    entry = await interrupted(api, transport, workbook())
    new, mid = await seed(api, entry)
    await change(
        api,
        """UPDATE raw_import_task SET triggered_by=:actor,dispatch_attempts=1,
       last_confirmed_at=UTC_TIMESTAMP(6),next_dispatch_at=UTC_TIMESTAMP(6)+INTERVAL 5 MINUTE
       WHERE task_type=2""",
        actor=actor,
    )
    tid = new["task_id"]
    with paused(transport, "prescan") as root:
        transport.client.send_task(TASK, args=[tid], task_id=mid, queue=QUEUE, ignore_result=True)
        for _ in range(200):
            if (root / "seen").exists() or list(transport.work.glob(f"finished-{tid}-*")):
                break
            await asyncio.sleep(0.05)
        assert (await status(api, tid))["status"] == 1, "type 2 execution not claimed"
        await wait_gate(transport, root)
        await lease(api, tid)
        await expire(api, tid)
        await scan(transport)
        successor = await child(api, transport, new)
        with worker(transport):
            await finished(api, successor)
            await markers(transport, f"finished-{successor['task_id']}-SUCCESS-*")
        before = await snapshot(api)
        (root / "release").touch()
        await markers(transport, f"finished-{tid}-*")
        if await snapshot(api) != before:
            pytest.fail("expired type 2 writer changed successor result")


async def test_manual_after_read_fault(api, transport):
    raw = workbook()
    with paused(transport, "read-fault") as root:
        entry = await admit(api, raw)
        await wait_gate(transport, root)
        (root / "release").touch()
        await markers(transport, "finished-*-SUCCESS-*")
    old = await existing(api, entry)
    assert len(old[1]) == 12
    prior = await status(api, entry["task_id"])
    assert prior["status"] == 3 and prior["success_rows"] == 2 and not prior["scan_complete"]
    ((issue,),) = await rows(
        api,
        """SELECT id FROM raw_import_error WHERE error_stage='READ'
       AND severity=1 AND status=0 AND task_id=:tid""",
        tid=int(entry["task_id"]),
    )
    accepted = result(await rescan(api, entry), 202)
    new = await child(api, transport, entry, actor=2)
    assert accepted["id"] == new["task_id"] and accepted["parent_task_id"] == entry["task_id"]
    assert await rows(
        api,
        """SELECT status,resolved_at,resolved_task_id FROM raw_import_error
        WHERE id=:id""",
        id=issue,
    ) == [(0, None, None)]
    with worker(transport):
        await finished(api, new)
        control = await admit(api, raw, org="2", key="reference")
        await finished(api, control)
    assert await status(api, entry["task_id"]) == prior
    assert await rows(
        api,
        """SELECT status,resolved_at IS NOT NULL,resolved_task_id
       FROM raw_import_error WHERE id=:id""",
        id=issue,
    ) == [(1, 1, int(new["task_id"]))]
    await retained(api, entry, old)
    assert await normalized(api, new) == await normalized(api, control)


async def test_manual_reject_unresolved_row_only(api, transport):
    async with api.db.begin() as db:
        await db.execute(
            text("""ALTER TABLE raw_data_record ADD CONSTRAINT reject_six
            CHECK(row_no<>6 OR JSON_UNQUOTE(JSON_EXTRACT(raw_data,'$[0]'))<>'001234')""")
        )
    try:
        with worker(transport):
            entry = await admit(api)
            await markers(transport, "finished-*-SUCCESS-*")
    finally:
        async with api.db.begin() as db:
            await db.execute(text("ALTER TABLE raw_data_record DROP CHECK reject_six"))
    task = await status(api, entry["task_id"])
    expect_counts(task, 3, 4, 3, 1)
    assert task["scan_complete"]
    before = await snapshot(api)
    result(await rescan(api, entry), 409)
    assert await snapshot(api) == before and transport.queue.qsize() == 0
