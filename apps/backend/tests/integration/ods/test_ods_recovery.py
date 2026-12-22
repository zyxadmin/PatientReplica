"""4A: signed intake and real queue, separate database and process observations."""

import asyncio
import hashlib
import json
import os
import socket
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from amqp import spec
from amqp.channel import Channel
from kombu import Connection, Producer
from kombu.exceptions import OperationalError
from ods_broker import TASK, worker
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_workbooks import workbook
from sqlalchemy import text
from test_ods_intake import BATCH, inventory, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_worker import expect_counts, markers, wait_for

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("PR_TEST_ODS_STACK") != "1", reason="Opt in to isolated ODS stack"
    ),
]
RECOVERY = "app.modules.ods.recovery"


@pytest.fixture
def sample():
    raw = Path(os.environ["PR_TEST_ODS_SAMPLE"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "2c8500120d6ce735560434c492e1bb3ba211f32adc7f008b5cc3b29e9c758b0d"
    )
    return ("private-marker.xlsx", raw)


@pytest.fixture(autouse=True)
def private_broker(transport, monkeypatch):
    # Other test modules can have cached an app connected to their own, now retired, broker.
    import app.workers

    monkeypatch.delitem(sys.modules, "app.workers.celery_app", raising=False)
    monkeypatch.delattr(app.workers, "celery_app", raising=False)
    from app.workers.celery_app import app as celery

    with celery.connection_for_write() as conn:
        assert conn.hostname == "127.0.0.1" and conn.port == int(transport.env["PR_BROKER_PORT"])
    try:
        yield
    finally:
        celery.close()
        sys.modules.pop("app.workers.celery_app", None)
        del app.workers.celery_app


async def rows(api, sql, **params):
    async with api.db.connect() as db:
        return (await db.execute(text(sql), params)).all()


async def change(api, sql, **params):
    async with api.db.begin() as db:
        assert (await db.execute(text(sql), params)).rowcount == 1


async def status(api, tid):
    return result(await api.get("/import-tasks/" + tid))


async def projection(api, tid, state, reason=None):
    task = await status(api, tid)
    history = result(await api.get(f"/files/{task['file_id']}/tasks"))
    assert history["total"] == 1 and history["items"] == [task]
    ((db_status, deadline, finished, active),) = await rows(
        api,
        """SELECT status,next_dispatch_at,finished_at,active_file_id
        FROM raw_import_task WHERE id=:id""",
        id=int(tid),
    )
    assert task["status"] == db_status == state
    assert task["dispatch_error_code"] == reason
    assert "private-marker" not in json.dumps(history)
    assert (deadline is not None) == (state == 0)
    assert (finished is not None) == (state >= 2)
    assert active == (int(task["file_id"]) if state in (0, 1) else None)
    for key, value in (("next_dispatch_at", deadline), ("finished_at", finished)):
        if value is None:
            assert task[key] is None
        else:
            assert datetime.fromisoformat(task[key]) == value.replace(tzinfo=UTC)
    return task


@contextmanager
def claim_barrier(stack):
    # Only this child imports the listener. Do not change the T9 worker or its timeout.
    hook = stack.work / "claim_hook"
    hook.mkdir()
    (hook / "sitecustomize.py").write_bytes(
        Path(__file__).with_name("ods_recovery_observer.py").read_bytes()
    )
    env = stack.env
    stack.env = env | {"T10_MODE": "claim", "PYTHONPATH": str(hook)}
    try:
        with worker(stack):
            stack.env = env
            try:
                yield
            finally:
                for name in ("located", "claimed"):
                    (stack.work / ("resume-" + name)).touch()
    finally:
        stack.env = env


def require_runner(stack):
    if not (stack.work / "app/modules/ods/recovery.py").is_file():
        pytest.fail(
            "4A: no production recovery entry point for committed waiting tasks", pytrace=False
        )


async def run_scan(stack, *args, env=None, script=None, expected=0):
    if script != "ods_api_exit.py":
        require_runner(stack)
    cmd = [script] if script else ["-m", RECOVERY]
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        *cmd,
        *args,
        cwd=stack.work,
        env=stack.env | (env or {}),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 35)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    for secret in ("private-marker", stack.env["MYSQL_PASSWORD"], stack.env["PR_BROKER_PASSWORD"]):
        if secret.encode() in output:
            pytest.fail("Sensitive recovery output", pytrace=False)
    assert proc.returncode == expected, "Recovery process failed"
    return output


async def verify_sample(api, receipt):
    (entry,) = receipt["files"]
    tid = entry["task_id"]
    task = await wait_for(api, entry)
    expect_counts(task, 2, 36, 36, 0)
    assert task["id"] == tid and task["retry_count"] == 0 and task["parent_task_id"] is None
    fid = entry["file_id"]
    expect_counts(result(await api.get("/files/" + fid)), 2, 36, 36, 0)
    expect_counts(result(await api.get(BATCH + "/" + receipt["batch_id"])), 2, 36, 36, 0)
    assert await rows(api, "SELECT COUNT(*),MIN(id) FROM raw_import_task") == [(1, int(tid))]
    assert await rows(
        api,
        """SELECT COUNT(*),COUNT(DISTINCT sheet_id,row_no),
        COUNT(DISTINCT task_id), MIN(task_id) FROM raw_data_record""",
    ) == [(71, 71, 1, int(tid))]
    assert await rows(
        api,
        """SELECT s.sheet_type,COUNT(r.id) FROM raw_file_sheet s
        LEFT JOIN raw_data_record r ON s.id=r.sheet_id GROUP BY s.id ORDER BY s.sheet_no""",
    ) == [("DICTIONARY", 35), *(("BUSINESS", n) for n in (12, 14, 2, 8))]
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_error") == [(0,)]
    assert len([p for p in api.root.iterdir() if p.is_file()]) == 1


async def test_exit_after_mysql_commit_before_dispatch(api, transport, sample):
    script = "ods_api_exit.py"
    (transport.work / script).write_bytes(Path(__file__).with_name(script).read_bytes())
    (transport.work / "sample.xlsx").write_bytes(sample[1])
    await run_scan(transport, script=script, expected=74)
    ((task_id, state, file_path),) = await rows(
        api,
        """SELECT t.id,t.status,f.file_path
        FROM raw_import_task t JOIN raw_file f ON f.id=t.file_id""",
    )
    original = api.root / file_path
    assert state == 0 and original.read_bytes() == sample[1]
    assert all(p.samefile(original) for p in api.root.rglob("*") if p.is_file())
    assert transport.queue.qsize() == 0
    receipt = result(await api.upload(sample), 202)
    assert receipt["files"][0]["task_id"] == str(task_id) and transport.queue.qsize() == 0
    print("API exited after real commit; original, replay and unclaimed task verified")
    require_runner(transport)
    step = await scheduling(api)
    assert step[0] == 0 and step[1] == 0 and step[2] is not None and step[3] == 1
    await due(api, str(task_id))
    with worker(transport):
        await run_scan(transport, "--once")
        await verify_sample(api, receipt)


async def test_worker_control(api, transport, sample):
    with claim_barrier(transport):
        receipt = result(await api.upload(sample), 202)
        tid = receipt["files"][0]["task_id"]
        await markers(transport, "located")
        assert (await status(api, tid))["status"] == 0
        (transport.work / "resume-located").touch()
        await markers(transport, "claimed")
        assert (await status(api, tid))["status"] == 1
        (transport.work / "resume-claimed").touch()
        await verify_sample(api, receipt)
        await markers(transport, "finished-*-SUCCESS-*")
        print("control: 1 task, 5 sheets, 36 business + 35 dictionary, 0 errors")


async def test_committed_outage_and_restart(api, transport, sample, monkeypatch):
    # Route the API producer alone to a reserved, non-listening loopback socket.
    # Keep the real test broker and worker online for positive controls.
    from app.workers.celery_app import app as celery

    original = celery.connection_for_write
    refused = []
    with socket.socket() as disconnected, monkeypatch.context() as patch:
        disconnected.bind(("127.0.0.1", 0))
        port = disconnected.getsockname()[1]

        def offline(*a, **kw):
            conn = original(*a, **kw)
            conn.port = port
            refused.append(conn.port)
            return conn

        patch.setattr(celery, "connection_for_write", offline)
        receipt = result(await api.upload(sample), 202)
    assert refused == [port]
    await inventory(api, 1, 1)
    tid = receipt["files"][0]["task_id"]
    assert result(await api.upload(sample), 202) == receipt
    assert transport.queue.qsize() == 0 and (await status(api, tid))["status"] == 0
    print("outage: signed 202, same replay, 1 committed original+task, queue empty")
    with worker(transport):
        # Observe the missed initial deadline on I8 before failing for the missing capability.
        if not (transport.work / "app/modules/ods/recovery.py").exists():
            await asyncio.sleep(32)
            assert transport.queue.qsize() == 0 and (await status(api, tid))["status"] == 0
            assert not list(transport.work.glob("finished-*"))
            print("after 32s: registered Worker, queue 0, waiting 1, worker completions 0")
        require_runner(transport)
        await due(api, tid)
        await run_scan(transport, "--once")
        await verify_sample(api, receipt)
        await run_scan(transport, "--once")
        assert transport.queue.qsize() == 0
        await markers(transport, "finished-*-SUCCESS-*")


async def test_first_failure_does_not_skip_second(api, transport, sample, monkeypatch):
    calls = []
    real = Producer.publish

    def break_first(self, body, **kwargs):
        calls.append(body[0][0])
        if len(calls) == 1:
            raise OperationalError("private-marker")
        return real(self, body, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Producer, "publish", break_first)
        receipt = result(await api.upload(sample, ("second.xlsx", workbook())), 202)
    await inventory(api, 1, 2)
    first, second = receipt["files"]
    print("two committed files, attempted messages", len(calls))
    assert calls == [first["task_id"], second["task_id"]]
    assert transport.queue.qsize() == 1
    with worker(transport):
        expect_counts(await wait_for(api, second), 2, 4, 4, 0)
        assert (await status(api, first["task_id"]))["status"] == 0
        await due(api, first["task_id"])
        await run_scan(transport, "--once")
        expect_counts(await wait_for(api, first), 2, 36, 36, 0)
        for item, total in ((first, 36), (second, 4)):
            await projection(api, item["task_id"], 2)
            expect_counts(result(await api.get("/files/" + item["file_id"])), 2, total, total, 0)
        expect_counts(result(await api.get(BATCH + "/" + receipt["batch_id"])), 2, 40, 40, 0)


async def test_lost_confirm_republishes_same_id(api, transport, sample, rabbit, monkeypatch):
    # Intercept the py-amqp wait *after* basic.publish, before it can observe basic.ack.
    real = Channel.wait
    observed = []

    def lose(self, method, *a, **kw):
        if isinstance(method, list) and spec.Basic.Ack in method:
            with Connection(rabbit.url) as conn, conn.SimpleQueue("ods_imports") as q:
                until = time.monotonic() + 3
                while q.qsize() == 0 and time.monotonic() < until:
                    time.sleep(0.02)
                observed.append(q.qsize())
            raise TimeoutError("private-marker")
        return real(self, method, *a, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(Channel, "wait", lose)
        receipt = result(await api.upload(sample), 202)
    assert observed == [1] and transport.queue.qsize() == 1
    tid = receipt["files"][0]["task_id"]
    await inventory(api, 1, 1)
    print("lost confirm: broker independently observed 1 before producer timeout, waiting 1")
    require_runner(transport)
    assert await rows(api, "SELECT dispatch_attempts,last_confirmed_at FROM raw_import_task") == [
        (1, None)
    ]
    await due(api, tid)
    await run_scan(transport, "--once")
    assert transport.queue.qsize() == 2
    ((mid,),) = await rows(api, "SELECT celery_task_id FROM raw_import_task")
    messages = [transport.queue.get_nowait() for _ in range(2)]
    for m in messages:
        assert m.headers["id"] == mid and m.headers["task"] == TASK
        assert m.payload[:2] == [[tid], {}] and m.properties["delivery_mode"] == 2
        assert "private-marker" not in str((m.headers, m.payload, m.properties))
    for m in messages:
        m.reject(requeue=True)
    with worker(transport):
        await markers(transport, "finished-*-SUCCESS-*", 2)
        await verify_sample(api, receipt)


async def due(api, tid):
    await change(
        api,
        """UPDATE raw_import_task SET next_dispatch_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND
        WHERE id=:id AND status=0 AND next_dispatch_at IS NOT NULL""",
        id=int(tid),
    )


@pytest.mark.parametrize("failure", ["connection", "unroutable", "nack", "unknown"])
async def test_safe_failure_detail(api, transport, sample, monkeypatch, failure):
    import logging

    from amqp.exceptions import MessageNacked

    from app.core.logging import JsonFormatter, logger

    events = []
    calls = []
    real = Producer.publish

    class Capture(logging.Handler):
        def emit(self, record):
            events.append(record)

    def fault(self, body, **kwargs):
        calls.append(kwargs["headers"]["id"])
        if failure == "unroutable":
            assert kwargs["mandatory"]
            kwargs["routing_key"] = "unbound-t10"
            return real(self, body, **kwargs)
        if failure == "connection":
            raise OperationalError("private-marker")
        if failure == "nack":
            raise MessageNacked("private-marker")
        raise TimeoutError("private-marker")

    monkeypatch.setattr(Producer, "publish", fault)
    h = Capture()
    logger.addHandler(h)
    try:
        receipt = result(await api.upload(sample), 202)
    finally:
        logger.removeHandler(h)
    assert len(calls) == 1 and transport.queue.qsize() == 0
    await inventory(api, 1, 1)
    entry = receipt["files"][0]
    rendered = "\n".join(JsonFormatter().format(e) for e in events)
    forbidden = (
        "private-marker",
        "001234",
        str(api.root),
        transport.env["MYSQL_PASSWORD"],
        transport.env["PR_BROKER_PASSWORD"],
        api.auth[1]["X-CSRF-Token"],
    )
    if any(value in rendered for value in forbidden):
        pytest.fail("unsafe diagnostic", pytrace=False)
    fields = [getattr(e, "fields", {}) for e in events if e.levelno >= logging.WARNING]
    assert any(
        str(f.get("task_id")) == entry["task_id"]
        and str(f.get("file_id")) == entry["file_id"]
        and str(f.get("batch_id")) == receipt["batch_id"]
        and f.get("attempt") == 1
        and f.get("reason") == failure
        and f.get("stage")
        for f in fields
    ), "4A: missing correlated safe dispatch warning for " + failure
    assert await rows(api, "SELECT dispatch_attempts,last_confirmed_at FROM raw_import_task") == [
        (1, None)
    ]


def reject(self, body, **kwargs):
    raise OperationalError("private-marker")


async def waiting(api, transport, sample, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Producer, "publish", reject)
        receipt = result(await api.upload(sample), 202)
    await inventory(api, 1, 1)
    assert transport.queue.qsize() == 0
    require_runner(transport)
    return receipt, receipt["files"][0]["task_id"]


async def scheduling(api):
    (row,) = await rows(
        api,
        """SELECT dispatch_attempts, last_confirmed_at IS NOT NULL,
        TIMESTAMPDIFF(MICROSECOND,UTC_TIMESTAMP(6),next_dispatch_at)/1000000,
        triggered_by,status,active_file_id FROM raw_import_task""",
    )
    return row


async def observer(stack, mode):
    script = "ods_recovery_observer.py"
    target = stack.work / script
    if not target.exists():
        target.write_bytes(Path(__file__).with_name(script).read_bytes())
    return await run_scan(
        stack, env={"T10_MODE": mode}, script=script, expected=73 if mode == "crash" else 0
    )


def overdue(output, receipt, expected):
    events = [json.loads(line) for line in output.splitlines() if b"ods_waiting_overdue" in line]
    if not expected:
        assert not events
        return
    entry = receipt["files"][0]
    assert any(
        e["event"] == "ods_waiting_overdue"
        and str(e["task_id"]) == entry["task_id"]
        and str(e["file_id"]) == entry["file_id"]
        and str(e["batch_id"]) == receipt["batch_id"]
        for e in events
    )


@pytest.mark.parametrize("last_ack", [False, True])
async def test_backoff_alert_budget_terminal(api, transport, sample, monkeypatch, last_ack):
    receipt, tid = await waiting(api, transport, sample, monkeypatch)
    first = await scheduling(api)
    assert (
        first[:2] == (1, 0)
        and 20 <= first[2] <= 31
        and first[3:] == (1, 0, int(receipt["files"][0]["file_id"]))
    )
    await projection(api, tid, 0)
    overdue(await run_scan(transport, "--once"), receipt, False)
    assert (await scheduling(api))[0] == 1 and transport.queue.qsize() == 0
    for attempt, delay in enumerate((60, 120, 300, 600, 900, 900, 900, 900, 900), start=2):
        if attempt in (2, 3):
            age = 280 if attempt == 2 else 301
            await change(
                api,
                "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL :age SECOND",
                age=age,
            )
        await due(api, tid)
        ack = last_ack and attempt == 10
        log = await observer(transport, "deliver" if ack else "refuse")
        if attempt in (2, 3):
            overdue(log, receipt, attempt == 3)
        step = await scheduling(api)
        assert step[:2] == (attempt, int(ack)) and step[4] == 0
        assert delay - 12 <= step[2] <= delay + 1
        assert len(list(transport.work.glob("attempt-*"))) == attempt - 1
        assert transport.queue.qsize() == int(ack)
    await run_scan(transport, "--once")
    await projection(api, tid, 0)
    assert (await scheduling(api))[:2] == (10, int(last_ack))
    await due(api, tid)
    await observer(transport, "deliver")
    assert transport.queue.qsize() == int(last_ack)
    if last_ack:
        with worker(transport):
            await markers(transport, "finished-*-SUCCESS-*")
    await terminal(api, transport, receipt, "DISPATCH_EXHAUSTED")
    assert (await scheduling(api))[0] == 10
    assert len(list(transport.work.glob("attempt-*"))) == 9


async def terminal(api, transport, receipt, reason):
    entry = receipt["files"][0]
    task = await projection(api, entry["task_id"], 4, reason)
    assert task["status"] == 4 and task["finished_at"] and not task["started_at"]
    assert not task["scan_complete"] and task["processed_rows"] == 0
    assert task["total_rows"] is None and task["progress_percent"] is None
    assert task["dispatch_error_code"] and not task["next_dispatch_at"]
    for path in ("/files/" + entry["file_id"], BATCH + "/" + receipt["batch_id"]):
        expect_counts(result(await api.get(path)), 4, 0, 0, 0)
    assert (await scheduling(api))[5] is None
    await run_scan(transport, "--once")
    assert await projection(api, entry["task_id"], 4, reason) == task
    assert await rows(api, "SELECT COUNT(*) FROM raw_data_record") == [(0,)]
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(1,)]
    assert len(list(api.root.iterdir())) == 1 and transport.queue.qsize() == 0


@pytest.mark.parametrize("expired", [False, True])
async def test_confirmed_backlog_and_late_delivery(api, transport, sample, expired):
    receipt = result(await api.upload(sample), 202)
    tid = receipt["files"][0]["task_id"]
    assert transport.queue.qsize() == 1
    require_runner(transport)
    step = await scheduling(api)
    assert step[:2] == (1, 1) and 280 <= step[2] <= 301
    await projection(api, tid, 0)
    await change(api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 301 SECOND")
    await due(api, tid)
    log = await run_scan(transport, "--once")
    overdue(log, receipt, True)
    observed = await scheduling(api)
    assert observed[:2] == (1, 1) and 880 <= observed[2] <= 901 and transport.queue.qsize() == 1
    if expired:
        await change(
            api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 86340 SECOND"
        )
        await due(api, tid)
        await run_scan(transport, "--once")
        await projection(api, tid, 0)
        step = await scheduling(api)
        assert step[:2] == (1, 1) and 0 < step[2] <= 60 and transport.queue.qsize() == 1
        await change(
            api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 86401 SECOND"
        )
        await due(api, tid)
        await run_scan(transport, "--once")
        assert (await status(api, tid))["status"] == 4 and transport.queue.qsize() == 1
        assert (await scheduling(api))[:2] == (1, 1)
    with worker(transport):
        await markers(transport, "finished-*-SUCCESS-*")
        if expired:
            await terminal(api, transport, receipt, "WAITING_TIMEOUT")
        else:
            await verify_sample(api, receipt)
            await projection(api, tid, 2)


@pytest.mark.parametrize("attempts", [1, 9])
async def test_absolute_deadline_preempts_retry_and_final_grace(
    api, transport, sample, monkeypatch, attempts
):
    receipt, tid = await waiting(api, transport, sample, monkeypatch)
    await change(
        api,
        """UPDATE raw_import_task SET dispatch_attempts=:attempts,
        created_at=UTC_TIMESTAMP(6)-INTERVAL 86340 SECOND""",
        attempts=attempts,
    )
    await due(api, tid)
    await observer(transport, "refuse")
    step = await scheduling(api)
    assert step[:2] == (attempts + 1, 0) and 0 < step[2] <= 60 and step[4] == 0
    await projection(api, tid, 0)
    await change(
        api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 86401 SECOND"
    )
    await due(api, tid)
    await observer(transport, "deliver")
    assert (await scheduling(api))[:2] == (attempts + 1, 0)
    assert len(list(transport.work.glob("attempt-*"))) == 1
    await terminal(api, transport, receipt, "WAITING_TIMEOUT")


async def test_crash_after_reservation_and_parallel_restart(api, transport, sample, monkeypatch):
    receipt, tid = await waiting(api, transport, sample, monkeypatch)
    await due(api, tid)
    await observer(transport, "crash")
    step = await scheduling(api)
    assert step[:2] == (2, 0) and 45 <= step[2] <= 61 and transport.queue.qsize() == 0
    await run_scan(transport, "--once")
    assert (await scheduling(api))[0] == 2 and transport.queue.qsize() == 0
    await due(api, tid)
    scans = [asyncio.create_task(observer(transport, "race")) for _ in range(2)]
    try:
        ready = await markers(transport, "ready-*", 2)
        assert len(set(p.name for p in ready)) == 2
        for p in ready:
            (transport.work / ("resume-" + p.name)).touch()
    finally:
        await asyncio.gather(*scans)
    assert len(list(transport.work.glob("attempt-*"))) == 2
    assert (await scheduling(api))[:2] == (3, 1) and transport.queue.qsize() == 1
    with worker(transport):
        await verify_sample(api, receipt)


@pytest.mark.parametrize("claimed", [False, True])
async def test_api_and_sweeper_late_ack(api, transport, sample, monkeypatch, claimed):
    # Hold the API thread after broker acceptance. The sweeper must never wait on API SQL locks.
    import threading

    real = Producer.publish
    gate = threading.Event()
    released = []

    def block(self, body, **kwargs):
        value = real(self, body, **kwargs)
        if kwargs.get("headers", {}).get("task") != TASK:
            return value
        (transport.work / "api-sent").touch()
        released.append(gate.wait(28))
        return value

    monkeypatch.setattr(Producer, "publish", block)
    upload = asyncio.create_task(api.upload(sample))
    try:
        await markers(transport, "api-sent")
        (
            (
                tid,
                state,
            ),
        ) = await rows(api, "SELECT id,status FROM raw_import_task")
        assert state == 0 and transport.queue.qsize() == 1
        if claimed:
            with worker(transport):
                await markers(transport, "finished-*-SUCCESS-*")
                assert (await status(api, str(tid)))["status"] == 2
                before = await rows(api, "SELECT * FROM raw_import_task")
        else:
            require_runner(transport)
            await run_scan(transport, "--once")
            assert transport.queue.qsize() == 1 and (await scheduling(api))[:2] == (1, 0)
            await asyncio.wait_for(due(api, str(tid)), 5)
            await run_scan(transport, "--once")
            assert transport.queue.qsize() == 2 and (await scheduling(api))[:2] == (2, 1)
            before = await rows(api, "SELECT * FROM raw_import_task")
    finally:
        gate.set()
        receipt = result(await upload, 202)
    assert released == [True]
    assert await rows(api, "SELECT * FROM raw_import_task") == before
    if claimed:
        await verify_sample(api, receipt)
        require_runner(transport)
        assert (await scheduling(api))[:2] == (1, 0)
        await projection(api, str(tid), 2)
        return
    with worker(transport):
        await markers(transport, "finished-*-SUCCESS-*", 2)
        await verify_sample(api, receipt)


@pytest.mark.parametrize("claim_first", [False, True])
async def test_claim_vs_expiry(api, transport, claim_first):
    receipt = result(await api.upload(("race.xlsx", workbook())), 202)
    tid = receipt["files"][0]["task_id"]
    # Basic.get leaves no consumer that could steal the requeued message from the Worker.
    message = transport.queue.get_nowait()
    assert message.payload[:2] == [[tid], {}]
    with claim_barrier(transport):
        message.reject(requeue=True)
        await markers(transport, "located")
        assert (await status(api, tid))["status"] == 0
        require_runner(transport)
        await change(
            api,
            """UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 25 HOUR,
            next_dispatch_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND""",
        )
        scan = asyncio.create_task(observer(transport, "race"))
        try:
            (ready,) = await markers(transport, "ready-*")
            if claim_first:
                (transport.work / "resume-located").touch()
                await markers(transport, "claimed")
                await projection(api, tid, 1)
            before = await rows(api, "SELECT * FROM raw_import_task")
            (transport.work / ("resume-" + ready.name)).touch()
        finally:
            await scan
        if claim_first:
            assert await rows(api, "SELECT * FROM raw_import_task") == before
        else:
            await projection(api, tid, 4, "WAITING_TIMEOUT")
            before = await rows(api, "SELECT * FROM raw_import_task")
            (transport.work / "resume-located").touch()
        (transport.work / "resume-claimed").touch()
        await markers(transport, "finished-*-SUCCESS-*")
        assert transport.queue.qsize() == 0 and not list(transport.work.glob("attempt-*"))
        if claim_first:
            expect_counts(await projection(api, tid, 2), 2, 4, 4, 0)
        else:
            assert await rows(api, "SELECT * FROM raw_import_task") == before
            await terminal(api, transport, receipt, "WAITING_TIMEOUT")


async def test_legacy_and_disabled_are_excluded(api, transport, sample):
    cfg = api.app.state.settings
    try:
        api.app.state.settings = cfg.model_copy(update={"ods_dispatch_enabled": False})
        result(await api.upload(sample), 202)
    finally:
        api.app.state.settings = cfg
    await inventory(api, 1, 1)
    require_runner(transport)
    assert (await scheduling(api))[:4] == (0, 0, None, 1)
    await change(api, "UPDATE raw_import_task SET created_at=UTC_TIMESTAMP(6)-INTERVAL 2 DAY")
    before = await rows(api, "SELECT * FROM raw_import_task")
    await run_scan(transport, "--once")
    assert await rows(api, "SELECT * FROM raw_import_task") == before
    assert transport.queue.qsize() == 0
    await change(
        api,
        """UPDATE raw_import_task SET triggered_by=NULL,
        created_at=UTC_TIMESTAMP(6)-INTERVAL 2 DAY""",
    )
    before = await rows(api, "SELECT * FROM raw_import_task")
    await run_scan(transport, "--once")
    assert await rows(api, "SELECT * FROM raw_import_task") == before
    assert transport.queue.qsize() == 0
    receipt = result(await api.upload(("other.xlsx", workbook()), key="new"), 202)
    tid = receipt["files"][0]["task_id"]
    await due(api, tid)
    before = await rows(api, "SELECT * FROM raw_import_task ORDER BY id")
    await run_scan(transport, "--once", env={"ODS_DISPATCH_ENABLED": "false"})
    assert await rows(api, "SELECT * FROM raw_import_task ORDER BY id") == before
    assert transport.queue.qsize() == 1


async def test_periodic_dispatch_recovers_without_manual_trigger(
    api, transport, sample, monkeypatch
):
    receipt, tid = await waiting(api, transport, sample, monkeypatch)
    with worker(transport):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            RECOVERY,
            cwd=transport.work,
            env=transport.env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            # The next attempt is initially in the future. Do not publish a control message.
            await asyncio.sleep(4)
            assert proc.returncode is None and (await status(api, tid))["status"] == 0
            await due(api, tid)
            await verify_sample(api, receipt)
            assert proc.returncode is None
        finally:
            if proc.returncode is None:
                proc.terminate()
            await asyncio.wait_for(proc.wait(), 10)
