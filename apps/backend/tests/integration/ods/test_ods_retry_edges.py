"""Independent database, real broker and API observations for type 1 boundary failures."""

import os
import socket

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import existing, queued, retained, scan, snapshot
from ods_retry import accept, done, initial, pending, post, totals
from ods_retry_jobs import seed
from ods_workbooks import workbook
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from test_ods_intake import api as api
from test_ods_intake import audit_failure, result
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import change, due, rows, status
from test_ods_recovery import private_broker as private_broker
from test_ods_worker import expect_counts

from tests.unit.test_operation_events import ACTIONS

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def test_catalog(api):
    response = await api.c.get("/api/v1/operation-logs/definitions", headers=api.auth[2])
    assert response.status_code == 200
    actions = response.json()["data"]
    expected = ACTIONS | {"ods.retry_failed_rows": ("ods", "重试失败行")}
    assert {a["action"]: (a["module"], a["name"]) for a in actions} == expected
    assert len(actions) == 38 and all(a["module_name"] for a in actions)


@pytest.mark.parametrize("committed", [True, False])
async def test_retry_receipt(api, transport, monkeypatch, committed):
    first = await initial(api, transport)
    before = await snapshot(api)
    observations = []
    dialect = api.db.sync_engine.dialect
    commit = dialect.do_commit

    def inserted(conn, cursor, statement, params, context, many):
        sql = statement.lower().replace(chr(96), "")
        if sql.startswith("insert into raw_import_task"):
            conn.info["retry_insert"] = True

    def lose(connection):
        if not connection.info.pop("retry_insert", False):
            return commit(connection)
        if committed:
            commit(connection)
        else:
            dialect.do_rollback(connection)
        observations.append(committed)
        raise SQLAlchemyError("private-marker")

    event.listen(api.db.sync_engine, "after_cursor_execute", inserted)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(dialect, "do_commit", lose)
            reply = await post(api, first, expected=first["task_id"])
    finally:
        event.remove(api.db.sync_engine, "after_cursor_execute", inserted)
    assert observations == [committed], "retry admission did not reach the COMMIT boundary"
    events = [e for e in api.events if e.action == "ods.retry_failed_rows"]
    if not committed:
        result(reply, 503)
        assert events == [audit_failure(api, reply, "ods.retry_failed_rows")]
        assert before == await snapshot(api) and transport.queue.qsize() == 0
        await accept(api, transport, first, 1)
        return
    accepted = result(reply, 202)
    assert (
        len(events) == 1
        and events[0].success
        and events[0].request_id == reply.headers["x-request-id"]
    )
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]
    await pending(api, transport, first, accepted["id"], 1, 2)
    result(await post(api, first, expected=first["task_id"]), 409)
    assert transport.queue.qsize() == 1


async def test_publish_after_recovery(api, transport, monkeypatch):
    from app.workers.celery_app import app as celery

    first = await initial(api, transport)
    original = celery.connection_for_write
    refused = []
    with socket.socket() as disconnected, monkeypatch.context() as patch:
        disconnected.bind(("127.0.0.1", 0))
        port = disconnected.getsockname()[1]

        def offline(*args, **kwargs):
            conn = original(*args, **kwargs)
            conn.port = port
            refused.append(port)
            return conn

        patch.setattr(celery, "connection_for_write", offline)
        job = result(await post(api, first), 202)
    assert refused == [port] and transport.queue.qsize() == 0
    assert job["task_type"] == 1 and job["parent_task_id"] == first["task_id"]
    ((attempts, confirmed, mid),) = await rows(
        api,
        """SELECT dispatch_attempts,
        last_confirmed_at,celery_task_id FROM raw_import_task WHERE task_type=1""",
    )
    assert (attempts, confirmed) == (1, None)
    await due(api, job["id"])
    await scan(transport)
    assert transport.queue.qsize() == 1
    msg = queued(transport, job["id"])
    assert msg.headers["id"] == mid
    msg.reject(requeue=True)
    with worker(transport):
        expect_counts(await done(api, transport, dict(first, task_id=job["id"])), 2, 1, 1, 0)
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(2,)]


async def check_exhaustion(api, issue_id, resolved_by=None):
    assert await rows(
        api,
        """SELECT status,resolved_task_id,resolved_at IS NOT NULL FROM raw_import_error
           WHERE id=:eid AND error_code='EXECUTION_EXHAUSTED'""",
        eid=issue_id,
    ) == [(int(resolved_by is not None), resolved_by, int(resolved_by is not None))]


async def expire_round(api, transport, current, old, history, issue_id=None):
    # Isolate scanner policy from worker support. Each simulated claim expires immediately.
    round_no = 1 if issue_id is None else 2
    for n in range(4 if round_no == 1 else 3):
        tid = int(current["task_id"])
        if round_no == 2:
            await check_exhaustion(api, issue_id)
        if round_no == 2 or n:
            queued(transport, tid).ack()
        await change(api, "UPDATE raw_file SET status=1 WHERE status=0")
        await change(
            api,
            """UPDATE raw_import_task SET status=1,started_at=UTC_TIMESTAMP(6)
            -INTERVAL 181 SECOND,lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND,
            next_dispatch_at=NULL WHERE id=:tid AND status=0""",
            tid=tid,
        )
        await scan(transport)
        await scan(transport)
        prior = await status(api, str(tid))
        assert prior["status"] == 4 and prior["finished_at"] and prior["processed_rows"] == 0
        assert prior["retry_count"] == round_no
        history[str(tid)] = prior
        if round_no == 2:
            await check_exhaustion(api, issue_id)
        assert await rows(api, "SELECT scan_complete,failed_rows FROM raw_file") == [(1, 1)]
        assert (await existing(api, current))[1] == old[1]
        children = await rows(
            api, "SELECT id,retry_count FROM raw_import_task WHERE parent_task_id=:t", t=tid
        )
        if n < 3:
            ((cid, retry),) = children
            assert retry == round_no
            await pending(api, transport, current, str(cid), 1, None)
            current = dict(current, task_id=str(cid))
        else:
            assert children == [] and transport.queue.qsize() == 0
    return current


@pytest.mark.parametrize("interrupt_again", [False, True])
async def test_budget_without_consumer(api, transport, interrupt_again):
    first = await initial(api, transport)
    old = await existing(api, first)
    history = {first["task_id"]: await status(api, first["task_id"])}
    current, _ = await seed(api, first, 1)
    current = await expire_round(api, transport, current, old, history)
    ((issue_id,),) = await rows(
        api,
        """SELECT id FROM raw_import_error
        WHERE status=0 AND error_code='EXECUTION_EXHAUSTED'""",
    )
    await check_exhaustion(api, issue_id)
    assert not [e for e in api.events if e.action == "ods.retry_failed_rows"]
    result(await post(api, current, action="rescan"), 409)
    last = await accept(api, transport, current, 1)
    await check_exhaustion(api, issue_id)
    if interrupt_again:
        last = await expire_round(api, transport, last, old, history, issue_id)
        await check_exhaustion(api, issue_id)
    with worker(transport):
        job = await done(api, transport, last)
    expect_counts(job, 2, 1, 1, 0)
    assert job["retry_count"] == 2
    await totals(api, last, 2, 4, 0)
    await check_exhaustion(api, issue_id, int(last["task_id"]))
    assert len([e for e in api.events if e.action == "ods.retry_failed_rows"]) == 1
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(len(history) + 1,)]
    for tid, prior in history.items():
        assert await status(api, tid) == prior
    assert await rows(
        api, "SELECT COUNT(*) FROM raw_import_error WHERE severity=1 AND status=0"
    ) == [(0,)]


async def test_valid_sheet_with_invalid_neighbor(api, transport):
    first = await initial(api, transport, raw=workbook(defect="partial"))
    old = await existing(api, first)
    ((blocker,),) = await rows(
        api, "SELECT id FROM raw_import_error WHERE error_code='INVALID_LAYOUT'"
    )
    result(await post(api, first, action="rescan"), 409)
    new = await accept(api, transport, first, 1)
    with worker(transport):
        expect_counts(await done(api, transport, new), 2, 1, 1, 0)
    await retained(api, first, old)
    assert await rows(
        api,
        """SELECT id,status,resolved_task_id FROM raw_import_error
        WHERE severity=1 AND status=0""",
    ) == [(blocker, 0, None)]
    file = result(await api.get("/files/" + first["file_id"]))
    expect_counts(file, 3, 4, 4, 0)
    assert file["recommended_action"] is None and file["action_block_reason"] == "STRUCTURE_ERROR"
