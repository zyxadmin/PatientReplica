"""Force competing HTTP transactions to overlap on separate MySQL connections."""

import asyncio
import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import paused, queued, wait_gate
from ods_retry import done, initial, post
from ods_void import (
    ACTIONS,
    FILE,
    REASON,
    aggregate,
    check_file,
    complete,
    history,
    marks,
    recorded,
    submitted,
    void,
)
from sqlalchemy import event
from sqlalchemy.util import await_only
from test_ods_intake import BATCH, audit_failure, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import private_broker as private_broker
from test_ods_recovery import rows

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


def statement(sql):
    return " ".join(sql.replace("`", "").lower().split())


def batch_lock(sql):
    return "from raw_import_batch " in sql and "for update" in sql


async def overlap(api, first, second, *, upload=False):
    # Wait after the owner's lock and before the contender's actual SQL. A request
    # returning before either observation is a failure, never evidence of contention.
    locked, attempt, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    owner = []
    engine = api.db.sync_engine

    def before(conn, cursor, sql, *args):
        sql = statement(sql)
        competing = (
            "from raw_file " in sql and "active_hash in" in sql if upload else batch_lock(sql)
        )
        if owner and conn is not owner[0] and competing:
            attempt.set()

    def after(conn, cursor, sql, *args):
        sql = statement(sql)
        holding = sql.startswith("update raw_file set") if upload else batch_lock(sql)
        if not owner and holding:
            owner.append(conn)
            locked.set()
            await_only(asyncio.wait_for(release.wait(), 10))

    async def reached(job, gate):
        observed = asyncio.create_task(gate.wait())
        try:
            await asyncio.wait([job, observed], timeout=8, return_when=asyncio.FIRST_COMPLETED)
            if not gate.is_set():
                code = job.result().status_code if job.done() else "timeout"
                pytest.fail(f"expected SQL barrier, got {code}")
        finally:
            observed.cancel()
            await asyncio.gather(observed, return_exceptions=True)

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    jobs = []
    try:
        jobs.append(asyncio.create_task(first()))
        await reached(jobs[0], locked)
        jobs.append(asyncio.create_task(second()))
        await reached(jobs[1], attempt)
        release.set()
        return await asyncio.wait_for(asyncio.gather(*jobs), 15)
    finally:
        release.set()
        event.remove(engine, "after_cursor_execute", after)
        event.remove(engine, "before_cursor_execute", before)
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


async def test_barrier_control(api, transport):
    entry = await initial(api, transport)

    def retry():
        return post(api, entry)

    accepted, rejected = await overlap(api, retry, lambda: post(api, entry, headers=api.auth[1]))
    assert result(accepted, 202)["parent_task_id"] == entry["task_id"]
    result(rejected, 409)
    assert transport.queue.qsize() == 1


@pytest.mark.parametrize("kind", [FILE, BATCH])
@pytest.mark.parametrize("void_first", [False, True])
async def test_retry_serializes(api, transport, kind, void_first):
    entry = await initial(api, transport)
    fid = entry["file_id"]
    bid = result(await api.get(f"/files/{fid}"))["batch_id"]
    prior = await history(api)

    def discard():
        return void(api, kind, bid if kind == BATCH else fid, uid=1)

    def retry():
        return post(api, entry, expected=entry["task_id"])

    if void_first:
        success, conflict = await overlap(api, discard, retry)
        result(success)
        recorded(api, success, kind, 1)
        await check_file(api, fid, uid=1)
        await aggregate(api, bid, count=0, status=6, ok=0)
        assert await history(api) == prior and transport.queue.qsize() == 0
    else:
        success, conflict = await overlap(api, retry, discard)
        job = result(success, 202)
        assert job["parent_task_id"] == entry["task_id"] and job["file_id"] == fid
        (valid,) = await marks(api)
        assert valid.voided_at is None and valid.active_hash == valid.file_hash
        assert await rows(api, "SELECT task_type,status FROM raw_import_task ORDER BY id") == [
            (0, 3),
            (1, 0),
        ]
        assert transport.queue.qsize() == 1
        queued(transport, job["id"]).ack()
    result(conflict, 409)
    audit_failure(
        api,
        conflict,
        "ods.retry_failed_rows" if void_first else ACTIONS[kind],
        2 if void_first else 1,
    )


@pytest.mark.parametrize("batch_first", [False, True])
async def test_file_and_batch(api, transport, batch_first):
    _, receipt = await complete(api, transport)
    bid = receipt["batch_id"]
    a, b = receipt["files"]
    prior = await history(api)

    def file():
        return void(api, FILE, a["file_id"], reason="first", uid=1)

    def batch():
        return void(api, BATCH, bid)

    if batch_first:
        whole, single = await overlap(api, batch, file)
        result(single, 409)
        audit_failure(api, single, ACTIONS[FILE], 1)
        await check_file(api, a["file_id"])
    else:
        single, whole = await overlap(api, file, batch)
        result(single)
        recorded(api, single, FILE, 1)
        await check_file(api, a["file_id"], reason="first", uid=1)
    assert result(whole) == await aggregate(api, bid, count=0, status=6, ok=0)
    recorded(api, whole, BATCH)
    await check_file(api, b["file_id"], reason=REASON)
    assert await history(api) == prior and transport.queue.qsize() == 0


async def test_replacement_overlaps_uncommitted_void(api, transport):
    files, receipt = await complete(api, transport, 1)
    fid = receipt["files"][0]["file_id"]

    def upload():
        return api.upload(*files, key="new-key")

    discarded, other = await overlap(api, lambda: void(api, FILE, fid), upload, upload=True)
    result(discarded)
    await check_file(api, fid)
    if other.status_code == 409:
        duplicate = result(other, 409)
        assert duplicate["code"] == "ODS_FILE_DUPLICATE"
        assert duplicate["files"][0]["existing_file_id"] == fid
        assert len(await marks(api)) == 1 and transport.queue.qsize() == 0
        other = await upload()
    fresh = result(other, 202)
    old, new = await marks(api)
    assert str(new.id) == fresh["files"][0]["file_id"] != fid
    assert old.active_hash is None and old.file_hash == new.active_hash == new.file_hash
    assert result(await api.upload(*files), 202) == receipt
    assert transport.queue.qsize() == 1


@pytest.mark.parametrize("point", ["after-block", "before-finish"])
async def test_sibling_finishes(api, transport, point):
    _, receipt = await submitted(api)
    a, b = receipt["files"]
    one, two = queued(transport, a["task_id"]), queued(transport, b["task_id"])
    with worker(transport):
        one.reject(requeue=True)
        assert (await done(api, transport, a))["status"] == 2
    with paused(transport, point) as gate:
        two.reject(requeue=True)
        await wait_gate(transport, gate)
        released = []

        def compete(conn, cursor, sql, *args):
            # The other process already holds the batch lock until its final commit.
            if point == "before-finish" and not released and batch_lock(statement(sql)):
                released.append(True)
                (gate / "release").touch()

        event.listen(api.db.sync_engine, "before_cursor_execute", compete)
        try:
            response = await void(api, FILE, a["file_id"])
            result(response)
            recorded(api, response, FILE)
            await check_file(api, a["file_id"])
            active = result(await api.get(BATCH + "/" + receipt["batch_id"]))
            assert active["file_count"] == 1
            if point == "before-finish":
                assert released and active["status"] == 2 and active["success_rows"] == 5
            else:
                assert active["status"] == 1
        finally:
            event.remove(api.db.sync_engine, "before_cursor_execute", compete)
            (gate / "release").touch()
        assert (await done(api, transport, b))["status"] == 2
    await aggregate(api, receipt["batch_id"], count=1, status=2, ok=5)
    assert transport.queue.qsize() == 0
