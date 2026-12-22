"""Tests below the HTTP admission boundary. Only actual, isolated consumers may write rows."""

import json
import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import (
    admit,
    existing,
    expire,
    lease,
    normalized,
    paused,
    queued,
    race,
    retained,
    scan,
    snapshot,
)
from ods_retry import accept, done, initial, pending, reject, totals
from ods_retry_jobs import after_delivery, deliver, formula_book, reached, repaired, seed
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import change, rows, status
from test_ods_recovery import private_broker as private_broker
from test_ods_retry_api import advice, flags, refusal
from test_ods_worker import expect_counts, markers

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def test_shared_control(api, transport):
    with worker(transport):
        entry = await admit(api, formula_book())
        expect_counts(await done(api, transport, entry), 2, 8, 8, 0)
    targets = await rows(
        api,
        """SELECT s.sheet_name,r.row_no,r.cell_meta FROM raw_data_record r
          JOIN raw_file_sheet s ON s.id=r.sheet_id WHERE s.sheet_type='BUSINESS'
          AND JSON_UNQUOTE(JSON_EXTRACT(r.raw_data,'$[0]'))='001234' ORDER BY s.sheet_no""",
    )
    assert [r[:2] for r in targets] == [("甲表", 6), ("乙表", 5)]
    for _, n, meta in targets:
        formula = json.loads(meta)["3"]
        assert formula["shared_origin"] == "C3" and formula["formula"] == f"=B{n}+1"


async def test_two_sheets_shared_formula(api, transport):
    raw = formula_book()
    async with reject(api.db, [5, 6]):
        with worker(transport):
            first = await admit(api, raw)
            expect_counts(await done(api, transport, first), 3, 8, 6, 2)
    old = await existing(api, first)
    targets = await rows(
        api,
        """SELECT sheet_id,open_row_no,id FROM raw_import_error
         WHERE open_row_no IS NOT NULL ORDER BY sheet_id""",
    )
    assert len(targets) == 2 and len({r.sheet_id for r in targets}) == 2
    new, mid = await seed(api, first, 2)
    with worker(transport):
        deliver(transport, new, mid)
        expect_counts(await after_delivery(api, transport, new), 2, 2, 2, 0)
        control = await admit(api, raw, key="reference", org="2")
        expect_counts(await done(api, transport, control), 2, 8, 8, 0)
    await retained(api, new, old)
    assert await normalized(api, new) == await normalized(api, control)
    inserted = (await existing(api, new))[1] - old[1]
    assert len(inserted) == 2
    assert {(r[1], r[2], r[3]) for r in inserted} == {
        (s, n, int(new["task_id"])) for s, n, _ in targets
    }
    for s, n, eid in targets:
        assert await rows(
            api,
            """SELECT status,resolved_task_id,resolved_at IS NOT NULL
          FROM raw_import_error WHERE id=:eid AND sheet_id=:s AND row_no=:n""",
            eid=eid,
            s=s,
            n=n,
        ) == [(1, int(new["task_id"]), 1)]


@pytest.mark.parametrize("mode", ["send", "timeout", "exhaust"])
async def test_dispatch(api, transport, mode):
    first = await initial(api, transport)
    old = await existing(api, first)
    new, mid = await seed(api, first, 1, sent=False)
    if mode == "timeout":
        await change(
            api,
            """UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 25 HOUR
                WHERE task_type=1""",
        )
    elif mode == "exhaust":
        await change(api, "UPDATE raw_import_task SET dispatch_attempts=10 WHERE task_type=1")
    await scan(transport)
    await scan(transport)
    if mode == "send":
        assert transport.queue.qsize() == 1, "waiting type 1 was not dispatched"
        await pending(api, transport, first, new["task_id"], 1, 2)
        assert queued(transport, new["task_id"]).headers["id"] == mid
        return
    task = await status(api, new["task_id"])
    assert task["status"] == 4 and not task["started_at"] and task["finished_at"]
    assert task["dispatch_error_code"] == (
        "WAITING_TIMEOUT" if mode == "timeout" else "DISPATCH_EXHAUSTED"
    )
    assert await existing(api, first) == old and transport.queue.qsize() == 0
    expect_counts(task, 4, 1, 0, 0)
    assert task["processed_rows"] == task["progress_percent"] == 0
    assert task["next_dispatch_at"] is None
    assert await rows(
        api,
        """SELECT active_file_id,lease_expires_at,next_dispatch_at,
        dispatch_attempts,last_confirmed_at FROM raw_import_task WHERE id=:tid""",
        tid=int(new["task_id"]),
    ) == [(None, None, None, 10 if mode == "exhaust" else 0, None)]
    await totals(api, new, 3, 4, 1)
    successor = await accept(api, transport, new, 1)
    # Hold the new message unacked so the Worker can only receive the expired one.
    message = queued(transport, successor["task_id"])
    before = await snapshot(api)
    with worker(transport):
        deliver(transport, new, mid)
        await markers(transport, f"finished-{new['task_id']}-SUCCESS-*")
    assert await snapshot(api) == before and transport.queue.qsize() == 0
    assert await status(api, new["task_id"]) == task
    message.reject(requeue=True)
    await pending(api, transport, new, successor["task_id"], 1, 2)
    with worker(transport):
        expect_counts(await done(api, transport, successor), 2, 1, 1, 0)
    await repaired(api, successor, old, {6: int(successor["task_id"])})
    assert await status(api, new["task_id"]) == task


@pytest.mark.parametrize("mode", ["duplicate", "lost-block", "rollback-block", "lost-finish"])
async def test_durable_retry(api, transport, mode):
    first = await initial(api, transport)
    original = await status(api, first["task_id"])
    old = await existing(api, first)
    new, mid = await seed(api, first, 1)
    if mode == "duplicate":
        with worker(transport):
            for _ in range(2):
                deliver(transport, new, mid)
            await after_delivery(api, transport, new, copies=2)
    else:
        with paused(transport, mode) as gate:
            deliver(transport, new, mid)
            await after_delivery(api, transport, new)
            assert (gate / "seen").exists()
            if mode != "lost-finish":
                assert not (gate / "unverified").exists()
                for name in ("raw_import_task", "raw_data_record", "raw_import_error"):
                    assert (gate / name).exists()
    await repaired(api, new, old, {6: int(new["task_id"])})
    await totals(api, new, 2, 4, 0)
    assert await status(api, first["task_id"]) == original
    before = await snapshot(api)
    await scan(transport)
    assert await snapshot(api) == before and transport.queue.qsize() == 0


@pytest.mark.parametrize("mode", ["missing", "tamper", "outside", "blank", "header"])
async def test_lost_target(api, transport, mode):
    first = await initial(api, transport)
    if mode in ("missing", "tamper"):
        (path,) = api.root.iterdir()
        if mode == "missing":
            path.rename(api.root.parent / "moved")
        else:
            data = path.read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    elif mode == "header":
        await change(api, "UPDATE raw_file_sheet SET headers=JSON_ARRAY() WHERE sheet_no=1")
    else:
        await change(
            api,
            "UPDATE raw_import_error SET row_no=:n WHERE open_row_no=6",
            n=4 if mode == "blank" else 99,
        )
    old = await existing(api, first)
    new, mid = await seed(api, first, 1)
    with worker(transport):
        deliver(transport, new, mid)
        task = await after_delivery(api, transport, new)
    assert task["status"] == 4 and task["success_rows"] == 0
    await retained(api, new, old)
    assert (await existing(api, new))[1] == old[1]
    assert await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error WHERE open_row_no IS NOT NULL
        AND resolved_task_id IS NULL AND resolved_at IS NULL""",
    ) == [(1,)]
    assert await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error
        WHERE task_id=:t AND status=0 AND severity=1 AND error_level<3""",
        t=int(new["task_id"]),
    ) == [(1,)]
    await scan(transport)
    assert transport.queue.qsize() == 0
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]
    reason = "ORIGINAL_INVALID" if mode in ("missing", "tamper") else "CONTENT_CONFLICT"
    await advice(api, new, None, reason)
    await flags(api, new, [])
    for action in ("retry-failed-rows", "rescan"):
        await refusal(api, transport, new, action=action, expected=new["task_id"])
        await refusal(api, transport, new, action=action)


@pytest.mark.parametrize(
    "mode", ["before-block", "after-block", "after-last", "expired-before-scan"]
)
async def test_recover_remaining(api, transport, mode):
    # The first two targets share a block. The third is committed before the final status.
    positions = (3, 5, 6)
    first = await initial(api, transport, positions)
    old = await existing(api, first)
    new, mid = await seed(api, first, 3)
    tid = new["task_id"]
    phase = {"after-last": "before-finish", "expired-before-scan": "after-block"}.get(mode, mode)
    with paused(transport, phase) as gate:
        deliver(transport, new, mid)
        await reached(transport, gate, tid)
        await lease(api, tid)
        count = {"before-block": 0, "after-block": 2, "before-finish": 3}[phase]
        expected = positions[:count]
        # Read from outside the paused transaction, before expiry or takeover can repair counters.
        progress = await status(api, tid)
        expect_counts(progress, 1, 3, count, 0)
        assert progress["processed_rows"] == count
        assert progress["progress_percent"] == pytest.approx(100 * count / 3)
        assert await rows(
            api,
            """SELECT total_rows,success_rows,failed_rows
          FROM raw_import_task WHERE id=:tid AND status=1""",
            tid=int(tid),
        ) == [(3, count, 0)]
        assert (
            await rows(
                api,
                """SELECT total_rows,success_rows,failed_rows FROM raw_file_sheet
          WHERE sheet_type='BUSINESS' UNION ALL SELECT total_rows,success_rows,failed_rows
          FROM raw_file UNION ALL SELECT total_rows,success_rows,failed_rows
          FROM raw_import_batch""",
            )
            == [(4, 1 + count, 3 - count)] * 3
        )
        assert await rows(
            api, "SELECT row_no FROM raw_data_record WHERE task_id=:t ORDER BY row_no", t=int(tid)
        ) == [(n,) for n in expected]
        assert await rows(
            api,
            """SELECT row_no FROM raw_import_error WHERE
           status=1 AND resolved_task_id=:t AND resolved_at IS NOT NULL ORDER BY row_no""",
            t=int(tid),
        ) == [(n,) for n in expected]
        assert await rows(api, "SELECT scan_complete,success_rows,failed_rows FROM raw_file") == [
            (1, 1 + count, 3 - count)
        ]
        if mode == "expired-before-scan":
            await expire(api, tid)
            assert await rows(
                api,
                """SELECT COUNT(*) FROM raw_import_task
                WHERE id=:tid AND status=1 AND lease_expires_at<UTC_TIMESTAMP(6)""",
                tid=int(tid),
            ) == [(1,)]
            before = await snapshot(api)
            (gate / "release").touch()
            await markers(transport, f"finished-{tid}-*")
            assert await snapshot(api) == before and transport.queue.qsize() == 0
        if mode == "after-block":
            await expire(api, tid)
            await race(api, transport, new)
            await finish_remaining(api, transport, new, old, expected)
            before = await snapshot(api)
            (gate / "release").touch()
            await markers(transport, f"finished-{tid}-*")
            assert await snapshot(api) == before
            return
    if mode != "expired-before-scan":
        queued(transport, tid).ack()
        await expire(api, tid)
    await scan(transport)
    await finish_remaining(api, transport, new, old, expected)


async def finish_remaining(api, stack, entry, old, committed):
    tid = entry["task_id"]
    prior = await status(api, tid)
    assert prior["finished_at"] and prior["success_rows"] == len(committed)
    assert prior["total_rows"] == 3 and prior["failed_rows"] == 0
    assert await rows(api, "SELECT scan_complete FROM raw_file") == [(1,)]
    if len(committed) == 3:
        assert stack.queue.qsize() == 0
        assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]
        expect_counts(prior, 2, 3, 3, 0)
        await repaired(api, entry, old, dict.fromkeys(committed, int(tid)))
    else:
        assert prior["status"] in (3, 4)
        ((child_id, retry),) = await rows(
            api,
            """SELECT id,retry_count FROM raw_import_task
          WHERE parent_task_id=:t""",
            t=int(tid),
        )
        assert retry == 1
        await pending(api, stack, entry, str(child_id), 3 - len(committed), None)
        successor = dict(entry, task_id=str(child_id))
        with worker(stack):
            await after_delivery(api, stack, successor)
        await repaired(
            api, successor, old, {n: int(tid) if n in committed else child_id for n in (3, 5, 6)}
        )
        assert await status(api, tid) == prior
    await totals(api, entry, 2, 4, 0)
    await scan(stack)
    assert stack.queue.qsize() == 0
