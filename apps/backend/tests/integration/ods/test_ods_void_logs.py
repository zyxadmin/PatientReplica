"""5A audit stores fixed failure details without disclosing a user's void reason."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_void import ACTIONS, FILE, check_file, complete, void
from test_ods_intake import BATCH, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import private_broker as private_broker
from test_ods_recovery import rows

from app.core.logging import logger
from app.modules.operation_logs.publisher import Publisher

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


@contextmanager
def consumer(stack):
    from app.workers.celery_app import DEAD, LOG_QUEUE, TASK

    env = stack.env
    assert env["MYSQL_DATABASE"].startswith("test_") and env["APP_ENV"] == "test"
    assert env["MYSQL_HOST"] == env["PR_BROKER_HOST"] == "127.0.0.1"
    assert not (stack.work / ".env").exists()
    with stack.client.connection_for_write(connect_timeout=5) as broker:
        assert broker.hostname == "127.0.0.1" and broker.port == int(env["PR_BROKER_PORT"])
        channel = broker.channel()
        DEAD(channel).declare()
        LOG_QUEUE(channel).declare()
        print("audit queues ready")
    capture = stack.work / "void-log-worker.txt"
    with capture.open("wb") as output:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "celery",
                "-A",
                "app.modules.operation_logs.consumer:app",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "--without-mingle",
                "--without-gossip",
                "-Q",
                "operation_logs",
                "--hostname",
                "audit@localhost",
                "--loglevel=INFO",
            ],
            cwd=stack.work,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                assert proc.poll() is None
                names = stack.client.control.inspect(
                    destination=["audit@localhost"], timeout=3
                ).registered()
                if names and TASK in names.get("audit@localhost", []):
                    break
            else:
                pytest.fail("log worker not registered")
            print("log worker registered")
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=20)
            output.flush()
            raw = capture.read_bytes()
            for secret in (
                "private-marker",
                "001234",
                env["MYSQL_PASSWORD"],
                env["PR_BROKER_PASSWORD"],
            ):
                assert secret.encode() not in raw


async def persisted(api, proc, rid, action, actor, *, failed=False):
    async with asyncio.timeout(45):
        while True:
            assert proc.poll() is None, "isolated log worker stopped"
            records = await rows(
                api,
                """SELECT action,operator_id,success,details FROM operation_logs
                                  WHERE request_id=:rid""",
                rid=rid,
            )
            if records:
                if failed:
                    [(name, uid, ok, details)] = records
                    assert (name, uid, ok) == (action, actor, 0)
                    assert json.loads(details) == {
                        "error_code": "ODS_ALREADY_VOIDED",
                        "error_message": "目标已作废，请刷新后查看",
                    }
                else:
                    assert records == [(action, actor, 1, None)]
                return
            await asyncio.sleep(0.2)


async def test_log_round_trip(api, transport, monkeypatch):
    _, receipt = await complete(api, transport)
    (upload,) = api.events
    publisher = Publisher()
    monkeypatch.setattr(api.app.state, "operation_publisher", publisher)
    with consumer(transport) as proc:
        publisher.start()
        try:
            publisher.submit(upload)
            await persisted(api, proc, upload.request_id, "ods.create_import_batch", 1)
            print("real upload audit consumed")
            requests = []
            for kind, key in ((FILE, receipt["files"][0]["file_id"]), (BATCH, receipt["batch_id"])):
                success = await void(api, kind, key)
                result(success)
                rid = success.headers["x-request-id"]
                await persisted(api, proc, rid, ACTIONS[kind], 2)
                requests.append(rid)
                repeat = await void(api, kind, key)
                assert result(repeat, 409)["code"] == "ODS_ALREADY_VOIDED"
                failed_rid = repeat.headers["x-request-id"]
                await persisted(api, proc, failed_rid, ACTIONS[kind], 2, failed=True)
                requests.append(failed_rid)
        finally:
            await publisher.close()
        assert await rows(api, "SELECT request_id FROM operation_logs ORDER BY id") == [
            (rid,) for rid in [upload.request_id, *requests]
        ]


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_log_offline(api, transport, monkeypatch, kind):
    _, receipt = await complete(api, transport, 1)
    fid = receipt["files"][0]["file_id"]
    monkeypatch.setattr(api.app.state, "operation_publisher", Publisher())
    observed = []

    class Watch(logging.Handler):
        def emit(self, record):
            if record.getMessage() == "operation_log_unavailable":
                observed.append(record.fields)

    watch = Watch()
    logger.addHandler(watch)
    try:
        response = await void(api, kind, fid if kind == FILE else receipt["batch_id"])
    finally:
        logger.removeHandler(watch)
    result(response)
    await check_file(api, fid)
    (warning,) = observed
    assert (
        warning["stage"] == "offline" and warning["request_id"] == response.headers["x-request-id"]
    )
    assert warning["event_id"] and "private-marker" not in str(warning)
    assert not await rows(
        api, "SELECT id FROM operation_logs WHERE request_id=:rid", rid=warning["request_id"]
    )
