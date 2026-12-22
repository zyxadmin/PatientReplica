"""Process barrier for the production recovery CLI. Runs only from the private test copy."""

import os
import runpy
import sys
import time
from pathlib import Path

from kombu import Producer
from kombu.exceptions import OperationalError
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

MODE = os.environ["T10_MODE"]
REAL = Producer.publish


def gate(name):
    if Path(name).exists():
        return
    Path(name).touch()
    deadline = time.monotonic() + 28
    while not Path("resume-" + name).exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(name)
        time.sleep(0.025)


def observe(self, body, **kwargs):
    if kwargs.get("headers", {}).get("task") == "ods.import_file":
        Path(f"attempt-{os.getpid()}-{time.monotonic_ns()}").touch()
        if MODE == "crash":
            os._exit(73)
        if MODE == "refuse":
            raise OperationalError("private-marker")
    return REAL(self, body, **kwargs)


if MODE in {"race", "claim"}:
    # Each case contains a single due task. Stop after its nonlocking read, before
    # the lock/recheck. A count query or an empty scan cannot satisfy the barrier.
    @event.listens_for(Engine, "after_cursor_execute")
    def selected(conn, cursor, statement, parameters, context, executemany):
        sql = " ".join(statement.lower().replace("`", "").split())
        if (
            sql.startswith("select ")
            and "raw_import_task" in sql
            and "for update" not in sql
            and "count(" not in sql
            and cursor.rowcount == 1
            and (MODE == "claim" or "next_dispatch_at" in sql)
        ):
            gate("located" if MODE == "claim" else "ready-" + str(os.getpid()))

    if MODE == "claim":

        @event.listens_for(Session, "after_commit")
        def claimed(session):
            if Path("located").exists():
                gate("claimed")


if __name__ == "__main__":
    assert os.environ["APP_ENV"] == "test" and os.environ["MYSQL_DATABASE"].startswith("test_")
    assert os.environ["PR_BROKER_HOST"] == os.environ["MYSQL_HOST"] == "127.0.0.1"
    assert Path("app/modules/ods/recovery.py").is_file()
    Producer.publish = observe
    sys.argv[1:] = ["--once"]
    runpy.run_module("app.modules.ods.recovery", run_name="__main__")
