"""Exercise the live HTTP server across an actual MySQL outage."""

import json
import socket
import time
from threading import Thread, Timer

import httpx
import pytest
import uvicorn
from sqlalchemy import event

from app.main import create_app
from scripts.export_openapi import TARGET


@pytest.mark.mysql
def test_health_across_mysql_restart(mysql, capsys):
    # Hold the socket from allocation until shutdown so we cannot probe another service.
    config = uvicorn.Config("app.main:app", host="127.0.0.1", port=0, log_config=None)
    server = uvicorn.Server(config)
    request_ids = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.05)
            with httpx.Client(base_url=base, timeout=6, trust_env=False) as client:
                contract = json.loads(TARGET.read_bytes())
                assert client.get("/openapi.json").json() == contract
                assert client.get("/docs").status_code == 200

                def probe(expected_status):
                    live = client.get("/api/v1/health/live")
                    ready = client.get("/api/v1/health/ready")
                    assert live.status_code == 200
                    assert live.json()["data"] == {"status": "ok"}
                    assert ready.status_code == expected_status, ready.text
                    if expected_status == 200:
                        assert ready.json()["data"] == {"status": "ready", "database": "ok"}
                        assert ready.json()["code"] == "SUCCESS"
                    else:
                        assert ready.json()["code"] == "DATABASE_UNAVAILABLE"
                        assert ready.json()["data"] is None
                    for response in (live, ready):
                        trace = response.headers["x-request-id"]
                        assert trace == response.json()["request_id"]
                        request_ids.append(trace)

                probe(200)
                mysql.stop()
                probe(503)
                mysql.start()
                probe(200)
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()

    logs = capsys.readouterr()
    assert mysql.settings.mysql_password.get_secret_value() not in logs.out + logs.err
    records = [json.loads(line) for line in logs.out.splitlines()]
    assert records[-1]["event"] == "shutdown"
    traced = [row for row in records if row.get("request_id") in request_ids]
    assert len(set(request_ids)) == 6
    assert [row["request_id"] for row in traced] == request_ids
    assert [row["path"] for row in traced] == ["/api/v1/health/live", "/api/v1/health/ready"] * 3
    assert [row["status_code"] for row in traced] == [200, 200, 200, 503, 200, 200]
    print(f"Uvicorn {base} live=200/200/200 ready=200/503/200 shutdown=ok")


@pytest.mark.mysql
@pytest.mark.asyncio
async def test_rollback_stall_is_bounded(mysql):
    app = create_app(mysql.settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        engine = app.state.sessions.kw["bind"].sync_engine
        assert (await client.get("/api/v1/health/ready")).status_code == 200
        phases = []
        # A watchdog restores the disposable database even if session cleanup hangs.
        watchdog = Timer(8, mysql.unpause)

        @event.listens_for(engine, "after_cursor_execute")
        def interrupt_after_select(conn, cursor, statement, *args):
            if statement == "SELECT 1" and not phases:
                mysql.pause()
                phases.append("paused")
                watchdog.start()

        @event.listens_for(engine, "rollback")
        def on_rollback(conn):
            phases.append("rollback")

        @event.listens_for(engine, "invalidate")
        def on_invalidation(connection, record, exception):
            phases.append("invalidated")

        try:
            start = time.monotonic()
            response = await client.get("/api/v1/health/ready")
            elapsed = time.monotonic() - start
            print(f"HTTP {response.status_code}, elapsed={elapsed:.2f}s, {phases}")
            assert phases == ["paused", "rollback", "invalidated"]
            assert response.status_code == 503
            assert response.json()["code"] == "DATABASE_UNAVAILABLE"
            assert elapsed < mysql.settings.db_connect_timeout + 1
            assert engine.pool.checkedout() == 0
        finally:
            if "paused" in phases:
                watchdog.join()
        assert (await client.get("/api/v1/health/ready")).status_code == 200
