"""4B: real Worker loss, execution fencing, automatic takeover and signed rescans."""

import asyncio
import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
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
    race,
    rescan,
    retained,
    scan,
    snapshot,
    totals_from_detail,
    wait_gate,
)
from ods_workbooks import workbook
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_intake import result
from test_ods_recovery import change, due, rows, status
from test_ods_recovery import private_broker as private_broker
from test_ods_worker import markers, wait_for

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def test_uninterrupted_control(api, transport):
    with paused(transport, "after-block") as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        assert len((await existing(api, entry))[1]) == 12
        (root / "release").touch()
        await finished(api, entry)
        await markers(transport, "finished-*-SUCCESS-*")
    sheets, records, issues = await normalized(api, entry)
    assert [s[2] for s in sheets] == ["BUSINESS", "DICTIONARY"]
    assert [r[:2] for r in records] == [(1, n) for n in (3, 5, 6, 7)] + [
        (2, n) for n in range(2, 12)
    ]
    assert len(issues) >= 3 and all(i[3] == 2 for i in issues)
    await totals_from_detail(api, entry, expected=2, business=4)


@pytest.mark.parametrize(
    ("point", "count"),
    [
        ("after-claim", 0),
        ("digest", 0),
        ("prescan", 0),
        ("before-block", 10),
        ("after-block", 12),
        ("after-last", 14),
        ("before-finish", 14),
    ],
)
async def test_worker_exit(api, transport, point, count):
    raw = workbook()
    with paused(transport, point) as root:
        entry = await admit(api, raw)
        await wait_gate(transport, root)
        old = await existing(api, entry)
        assert len(old[1]) == count
        tid = entry["task_id"]
        progress = await status(api, tid)
        assert progress["status"] == 1 and progress["success_rows"] == max(0, count - 10)
        assert progress["total_rows"] is None and progress["progress_percent"] is None
    # Closing the context terminates the paused OS process without releasing the barrier.
    message = queued(transport, tid)
    assert message.delivery_info["redelivered"]
    with worker(transport):
        message.reject(requeue=True)
        await markers(transport, f"finished-{tid}-SUCCESS-*")
    assert await existing(api, entry) == old and await status(api, tid) == progress
    await expire(api, tid)
    await scan(transport)
    print(
        "Worker killed",
        point,
        "durable",
        count,
        "tasks after scan",
        await rows(api, "SELECT task_type,status FROM raw_import_task ORDER BY id"),
    )
    new = await child(api, transport, entry)
    prior = await status(api, tid)
    assert prior["success_rows"] == progress["success_rows"] and prior["failed_rows"] == 0
    with worker(transport):
        await finished(api, new)
        control = await admit(api, raw, org="2", key="reference")
        await finished(api, control)
    assert await status(api, tid) == prior
    await retained(api, entry, old)
    assert await normalized(api, new) == await normalized(api, control)
    current = (await existing(api, entry))[1]
    assert len(current) == 14 and all(r[3] == int(new["task_id"]) for r in current - old[1])


@pytest.mark.parametrize("mode", ["lost-block", "rollback-block", "lost-finish", "after-finish"])
async def test_actual_commit_without_reply(api, transport, mode):
    raw = workbook()
    with paused(transport, mode) as root:
        entry = await admit(api, raw)
        await wait_gate(transport, root)
        if mode != "after-finish":
            await markers(transport, "finished-*")
    if mode == "after-finish":
        message = queued(transport, entry["task_id"])
        with worker(transport):
            message.reject(requeue=True)
            await markers(transport, "finished-*-SUCCESS-*")
    await scan(transport)
    await finished(api, entry)
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(1,)]
    assert len((await existing(api, entry))[1]) == 14
    assert not await rows(api, "SELECT id FROM raw_import_error WHERE severity=1")
    if mode in ("lost-block", "rollback-block"):
        for table in ("raw_import_task", "raw_data_record", "raw_import_error"):
            assert (root / table).exists()
        assert not (root / "unverified").exists(), "next write preceded independent durable reread"
    with worker(transport):
        control = await admit(api, raw, org="2", key="reference")
        await finished(api, control)
    assert await normalized(api, entry) == await normalized(api, control)
    assert await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error WHERE file_id=:fid
        AND severity=2 AND status=0""",
        fid=int(entry["file_id"]),
    ) == [(3,)]


@pytest.mark.parametrize("point", ["prescan", "after-block", "late-error", "after-last"])
async def test_stale_writer_after_replacement(api, transport, point):
    with paused(transport, point) as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        await expire(api, entry["task_id"])
        await scan(transport)
        new = await child(api, transport, entry)
        with worker(transport):
            await finished(api, new)
            await markers(transport, f"finished-{new['task_id']}-SUCCESS-*")
        before = await snapshot(api)
        (root / "release").touch()
        await markers(transport, f"finished-{entry['task_id']}-*")
        assert await snapshot(api) == before, "late writer changed committed data"
        assert transport.queue.qsize() == 0


async def test_expired_without_replacement(api, transport):
    with paused(transport, "after-block") as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        await expire(api, entry["task_id"])
        before = await snapshot(api)
        (root / "release").touch()
        await markers(transport, "finished-*")
        assert await snapshot(api) == before, "expired execution resumed before takeover"


@pytest.mark.parametrize("refresh", [False, True])
async def test_two_scanners_recheck(api, transport, refresh):
    with paused(transport, "after-claim") as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        await expire(api, entry["task_id"])
        await race(api, transport, entry, refresh=refresh)
        if refresh:
            await lease(api, entry["task_id"])
            assert await rows(api, "SELECT status FROM raw_import_task") == [(1,)]
            assert transport.queue.qsize() == 0
        else:
            await child(api, transport, entry)


@pytest.mark.parametrize("mode", ["prescan", "progress"])
async def test_heartbeat_requires_progress(api, transport, mode):
    with paused(transport, mode) as root:
        entry = await admit(api, workbook(extra=130))
        await markers(transport, mode + ("/reading" if mode == "progress" else "/seen"))
        tid = entry["task_id"]
        initial = await lease(api, tid)
        # Both readers remain in the same XML pass across three heartbeat cycles.
        previous = initial
        for delay, low, high in ((36, 30, 41), (34, 62, 76), (37, 98, 114)):
            pulse = root / "alive"
            stamp = pulse.stat().st_mtime_ns if mode == "prescan" else None
            await asyncio.sleep(delay)
            assert not list(transport.work.glob(f"finished-{tid}-*"))
            if mode == "progress":
                assert (root / f"step-{low}").exists() and not (root / f"step-{high}").exists()
                ((deadline,),) = await rows(
                    api,
                    """SELECT lease_expires_at FROM raw_import_task
                    WHERE status=1 AND id=:id AND lease_expires_at>UTC_TIMESTAMP(6)""",
                    id=int(tid),
                )
                advance = (deadline - previous).total_seconds()
                assert 23 <= advance <= 40
                previous = deadline
            else:
                assert pulse.stat().st_mtime_ns > stamp and not (root / "release").exists()
                if low == 62:
                    frozen = await snapshot(api)
                if low == 98:
                    assert await snapshot(api) == frozen, "stalled reader is still renewing"
        await scan(transport)
        assert await rows(api, "SELECT status FROM raw_import_task") == [(1,)]
        assert transport.queue.qsize() == 0
        if mode == "progress":
            await finished(api, entry, count=134)
        else:
            assert not (root / "timeout").exists() and not (root / "release").exists()


async def test_old_processing_without_deadline(api, transport):
    with paused(transport, "after-claim") as root:
        entry = await admit(api)
        await wait_gate(transport, root)
        await change(
            api,
            """UPDATE raw_import_task SET lease_expires_at=NULL, triggered_by=NULL,
             started_at=UTC_TIMESTAMP(6)-INTERVAL 1 DAY WHERE status=1""",
        )
        before = await snapshot(api)
        await scan(transport)
        assert await snapshot(api) == before and transport.queue.qsize() == 0
        assert (await status(api, entry["task_id"]))["status"] == 1


async def timed_out(api, stack):
    entry = await admit(api)
    tid = entry["task_id"]
    queued(stack, tid).ack()
    await change(api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 25 HOUR")
    await due(api, tid)
    await scan(stack)
    task = await status(api, tid)
    assert task["dispatch_error_code"] == "WAITING_TIMEOUT" and task["status"] == 4
    return entry


async def test_manual_concurrent_and_replay(api, transport):
    entry = await timed_out(api, transport)
    tid = entry["task_id"]
    prior = await status(api, tid)
    responses = await asyncio.gather(rescan(api, entry), rescan(api, entry))
    assert sorted(r.status_code for r in responses) == [202, 409]
    success, conflict = sorted(responses, key=lambda r: r.status_code)
    accepted = result(success, 202)
    result(conflict, 409)
    new = await child(api, transport, entry, actor=2)
    assert accepted["id"] == new["task_id"] and accepted["task_type"] == 2
    assert accepted["file_id"] == entry["file_id"] and accepted["parent_task_id"] == tid
    history = result(await api.get("/files/" + entry["file_id"] + "/tasks"))
    assert history["total"] == 2 and {j["id"] for j in history["items"]} == {new["task_id"], tid}
    logs = [e for e in api.events if e.request_id == success.headers["x-request-id"]]
    assert len(logs) == 1 and logs[0].operator_id == 2 and logs[0].success
    assert logs[0].action.startswith("ods.") and logs[0].action != "ods.create_import_batch"
    assert "private-marker" not in str(logs)
    with worker(transport):
        await finished(api, new)
    assert await status(api, tid) == prior
    result(await rescan(api, entry), 409)
    assert transport.queue.qsize() == 0
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]


async def test_rescan_authorization(api, transport):
    entry = await timed_out(api, transport)
    before = await snapshot(api)
    auth = api.auth[2]
    for headers, code in (
        ({}, 401),
        ({"Cookie": auth["Cookie"], "Origin": auth["Origin"]}, 403),
        (auth | {"Origin": "https://other.example.test"}, 403),
    ):
        result(await rescan(api, entry, headers=headers), code)
    assert await snapshot(api) == before and transport.queue.qsize() == 0
    result(await rescan(api, dict(entry, file_id="18446744073709551615")), 404)


@pytest.mark.parametrize(
    "state",
    [
        "waiting",
        "processing",
        "success",
        "structure",
        "partial",
        "resource",
        "void",
        "missing",
        "tampered",
    ],
)
async def test_refuse_inapplicable(api, transport, state):
    if state in ("void", "missing", "tampered"):
        entry = await timed_out(api, transport)
        if state == "void":
            await change(
                api,
                """UPDATE raw_file SET voided_at=UTC_TIMESTAMP(6),
                             voided_by=1,void_reason='private-marker'""",
            )
        else:
            (path,) = api.root.iterdir()
            if state == "missing":
                path.rename(api.root.parent / "missing")
            else:
                raw = path.read_bytes()
                path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
    elif state == "waiting":
        entry = await admit(api)
    elif state == "processing":
        with paused(transport, "after-claim") as root:
            entry = await admit(api)
            await wait_gate(transport, root)
        queued(transport, entry["task_id"]).ack()
    else:
        if state == "resource":
            transport.env["ODS_MAX_EXPANDED_BYTES"] = "1"
        with worker(transport):
            entry = await admit(
                api, workbook(defect={"structure": "mapping", "partial": "partial"}.get(state))
            )
            task = await wait_for(api, entry)
            assert (
                task["status"] == {"resource": 4, "structure": 4, "success": 2, "partial": 3}[state]
            )
            await markers(transport, "finished-*-SUCCESS-*")
        await scan(transport)
        assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(1,)]
    before = await snapshot(api)
    depth = transport.queue.qsize()
    result(await rescan(api, entry), 409)
    assert await snapshot(api) == before and transport.queue.qsize() == depth


async def test_restart_budget_and_manual_reset(api, transport):
    raw = workbook()
    entry = await admit(api, raw)
    history = {}
    blockers = set()
    for cycle in range(2):
        if cycle:
            accepted = result(await rescan(api, entry), 202)
            entry = await child(api, transport, entry, actor=2)
            assert accepted["id"] == entry["task_id"]
        for i in range(4):
            # Round one preserves a committed business block. Round two never reaches
            # a business row, so a new task must not inherit its predecessor's progress.
            point = "after-block" if (cycle, i) == (0, 3) else "prescan"
            tid = entry["task_id"]
            msg = queued(transport, tid)
            with paused(transport, f"{point}@{cycle}-{i}") as root:
                msg.reject(requeue=True)
                await wait_gate(transport, root)
                if cycle or i:
                    await lease(api, tid)
                current = await status(api, tid)
                assert current["processed_rows"] == (2 if point == "after-block" else 0)
                await still_open(api, blockers)
            queued(transport, tid).ack()
            await expire(api, tid)
            await scan(transport)
            if i < 3:
                entry = await child(api, transport, entry)
            prior = await status(api, tid)
            assert prior["status"] in (3, 4) and prior["finished_at"]
            assert prior["success_rows"] == current["processed_rows"] and prior["failed_rows"] == 0
            history[tid] = prior
            await scan(transport)
            assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [
                (cycle * 4 + i + 1 + int(i < 3),)
            ]
            assert transport.queue.qsize() == int(i < 3)
            for old, expected in history.items():
                assert await status(api, old) == expected
        await totals_from_detail(api, entry, 3, 2)
        await still_open(api, blockers)
        issues = await rows(
            api,
            """SELECT id,task_id,error_code,error_level FROM raw_import_error
           WHERE severity=1 AND status=0""",
        )
        assert issues and all(
            r.error_code == "EXECUTION_EXHAUSTED" and r.error_level == 1 for r in issues
        )
        newly_created = {r.id for r in issues} - blockers
        assert len(newly_created) <= 1 and all(
            str(r.task_id) == tid for r in issues if r.id in newly_created
        )
        blockers.update(newly_created)
        await still_open(api, blockers)
    result(await rescan(api, entry), 202)
    success = await child(api, transport, entry, actor=2)
    msg = queued(transport, success["task_id"])
    with paused(transport, "prescan@final") as root:
        msg.reject(requeue=True)
        await wait_gate(transport, root)
        await lease(api, success["task_id"])
        await still_open(api, blockers)
        (root / "release").touch()
        await finished(api, success)
    for old, expected in history.items():
        assert await status(api, old) == expected
    for issue in blockers:
        assert await rows(
            api,
            """SELECT e.status,t.id,
             e.resolved_at BETWEEN t.started_at AND t.finished_at
             FROM raw_import_error e JOIN raw_import_task t ON t.id=e.resolved_task_id
             WHERE e.id=:id AND e.error_code='EXECUTION_EXHAUSTED'""",
            id=issue,
        ) == [(1, int(success["task_id"]), 1)]
    assert not await rows(api, "SELECT id FROM raw_import_error WHERE severity=1 AND status=0")


async def still_open(api, blockers):
    for issue in blockers:
        assert await rows(
            api,
            """SELECT status,resolved_task_id,resolved_at FROM raw_import_error
              WHERE id=:id AND error_code='EXECUTION_EXHAUSTED'""",
            id=issue,
        ) == [(0, None, None)]


@pytest.mark.parametrize(
    "fault", ["raw", "meta", "header", "extra", "moved", "gap", "partial", "tampered", "missing"]
)
async def test_existing_coordinates(api, transport, fault):
    raw = workbook(defect="partial" if fault == "partial" else None)
    with paused(transport, "after-last") as root:
        entry = await admit(api, raw)
        await wait_gate(transport, root)
    tid = entry["task_id"]
    queued(transport, tid).ack()
    assert len((await existing(api, entry))[1]) == (16 if fault == "partial" else 14)
    if fault == "header":
        await change(api, "UPDATE raw_file_sheet SET headers=JSON_ARRAY() WHERE sheet_no=1")
    elif fault == "extra":
        await change(
            api,
            """INSERT INTO raw_data_record
        (batch_id,file_id,task_id,sheet_id,row_no,raw_data,cell_meta)
        SELECT batch_id,file_id,task_id,sheet_id,99,raw_data,cell_meta FROM raw_data_record
        WHERE row_no=5 AND sheet_id=(SELECT id FROM raw_file_sheet WHERE sheet_no=1)""",
        )
    elif fault not in ("partial", "tampered", "missing"):
        sql = {
            "raw": "UPDATE raw_data_record SET raw_data=JSON_ARRAY('changed')",
            "meta": "UPDATE raw_data_record SET cell_meta=NULL",
            "moved": "UPDATE raw_data_record SET row_no=4",
            "gap": "DELETE FROM raw_data_record",
        }[fault]
        await change(
            api,
            sql + " WHERE row_no=3 AND sheet_id=(SELECT id FROM raw_file_sheet WHERE sheet_no=1)",
        )
    old = await existing(api, entry)
    await expire(api, tid)
    await scan(transport)
    new = await child(api, transport, entry)
    if fault in ("tampered", "missing"):
        (path,) = api.root.iterdir()
        if fault == "missing":
            path.rename(api.root.parent / "removed")
        else:
            path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with worker(transport):
        task = await wait_for(api, new)
        await markers(transport, f"finished-{new['task_id']}-*")
        if fault in ("gap", "partial"):
            await finished(api, new, 3 if fault == "partial" else 2)
            control = await admit(api, raw, org="2", key="control")
            await finished(api, control, 3 if fault == "partial" else 2)
            assert await normalized(api, entry) == await normalized(api, control)
            if fault == "gap":
                added = (await existing(api, entry))[1] - old[1]
                assert len(added) == 1 and next(iter(added))[2:4] == (3, int(new["task_id"]))
        else:
            assert task["status"] in (3, 4)
            # Inconsistent coordinates are not row-local insert failures. Stored rows
            # remain in the physical totals. A new attempt counts only verified positions.
            await totals_from_detail(api, entry, 3, 5 if fault == "extra" else 4)
            maximum = {
                "missing": 0,
                "tampered": 0,
                "header": 0,
                "raw": 3,
                "meta": 3,
                "extra": 4,
                "moved": 3,
            }[fault]
            assert task["failed_rows"] == 0 and task["processed_rows"] == task["success_rows"]
            assert 0 <= task["success_rows"] <= maximum
            assert not await rows(
                api,
                """SELECT id FROM raw_data_record
                    WHERE task_id=:tid""",
                tid=int(new["task_id"]),
            )
            assert result(await api.get("/files/" + entry["file_id"]))["status"] in (3, 4)
            assert await rows(api, "SELECT status FROM raw_import_batch") in ([(3,)], [(4,)])
            assert await rows(
                api,
                """SELECT id FROM raw_import_error WHERE severity=1
                AND status=0 AND task_id=:id""",
                id=int(new["task_id"]),
            )
            assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]
    await retained(api, entry, old)
    await scan(transport)
    assert transport.queue.qsize() == 0
    assert await rows(
        api, "SELECT COUNT(*) FROM raw_import_task WHERE file_id=:fid", fid=int(entry["file_id"])
    ) == [(2,)]
