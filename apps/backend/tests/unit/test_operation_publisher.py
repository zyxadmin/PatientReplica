import asyncio
import threading
from uuid import uuid4

import pytest


def event():
    from app.modules.operation_logs.events import Event

    return Event.model_validate(
        dict(
            event_id=str(uuid4()),
            operator_id=1,
            operator_name="示例",
            action="auth.login",
            ip_address=None,
            success=True,
            details=None,
            request_id=uuid4().hex,
            created_at="2026-12-01T00:00:00Z",
        )
    )


@pytest.mark.asyncio
async def test_bounded_publisher(monkeypatch, capsys, caplog):
    from app.modules.operation_logs import publisher

    entered, release = threading.Event(), threading.Event()
    attempts = []

    def slow(message):
        attempts.append(message["event_id"])
        entered.set()
        release.wait(4)
        raise OSError("private-fault-canary")

    monkeypatch.setattr(publisher, "publish", slow)
    monkeypatch.setenv("PR_BROKER_PASSWORD", "test-only")
    first, second, overflow = event(), event(), event()
    p = publisher.Publisher(capacity=1)
    p.start()
    try:
        p.submit(first)
        assert await asyncio.to_thread(entered.wait, 1)
        p.submit(second)
        p.submit(overflow)
        assert len(attempts) == 1
    finally:
        release.set()
        await p.close()
    assert 1 <= attempts.count(str(first.event_id)) <= 3
    assert 1 <= attempts.count(str(second.event_id)) <= 3
    assert str(overflow.event_id) not in attempts
    out = capsys.readouterr()
    assert "private-fault-canary" not in out.out + out.err + caplog.text


def test_worker_config(monkeypatch):
    from app.core.config import DatabaseSettings

    for k, v in dict(
        APP_ENV="production",
        MYSQL_HOST="db.example.test",
        MYSQL_DATABASE="isolated",
        MYSQL_USER="writer",
        MYSQL_PASSWORD="test-only",
    ).items():
        monkeypatch.setenv(k, v)
    assert DatabaseSettings(_env_file=None).mysql_host == "db.example.test"
    monkeypatch.setenv("MYSQL_SERVER_PUBLIC_KEY", "invalid")
    with pytest.raises(ValueError):
        DatabaseSettings(_env_file=None)
