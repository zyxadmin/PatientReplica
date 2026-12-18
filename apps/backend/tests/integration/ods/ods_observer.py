"""Test-only instrumentation copied beside the isolated app, never imported by production."""

import os
import sys
import time
from pathlib import Path
from uuid import uuid4

from celery import signals
from sqlalchemy import Engine, event

from app.workers.celery_app import app

HERE = Path.cwd()
MODE = os.environ.get("OBSERVE", "")


def pause(name):
    marker = HERE / name
    if marker.exists():
        return
    marker.touch()
    deadline = time.monotonic() + 40
    while not (HERE / ("resume-" + name)).exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(name)
        time.sleep(0.04)


@signals.task_prerun.connect
def before_task(sender, args, **kwargs):
    if sender.name == "ods.import_file" and MODE == "parallel":
        (HERE / f"start-{args[0]}-{os.getpid()}").touch()
        pause(f"gate-{os.getpid()}")


@signals.task_postrun.connect
def finished(sender, args, state, **kwargs):
    if sender.name == "ods.import_file":
        (HERE / f"finished-{args[0]}-{state}-{uuid4().hex}").touch()


@event.listens_for(Engine, "before_cursor_execute")
def statements(conn, cursor, statement, parameters, context, executemany):
    if MODE != "chunks" or "insert into raw_data_record" not in statement.lower():
        return
    # Distinct synthetic visit codes identify test blocks, never persist SQL/parameters.
    for index, visit in ((2, "000008"), (1, "000007"), (3, "000009")):
        if f'"{visit}"' in str(parameters):
            conn.info["block"] = index
            if executemany or "), (" in statement:
                (HERE / f"multi-{index}").touch()
            break


@event.listens_for(Engine, "handle_error")
def rejected(context):
    if MODE == "chunks" and "private-marker" in str(context.original_exception):
        (HERE / "rejected").touch()


@event.listens_for(Engine, "rollback_savepoint")
@event.listens_for(Engine, "rollback")
def rollback(conn, *args):
    if MODE == "chunks" and (HERE / "rejected").exists():
        (HERE / "rolled-back").touch()
    conn.info.pop("block", None)


@event.listens_for(Engine, "commit")
def committing(conn):
    block = conn.info.pop("block", None)
    if block:
        pause(f"commit-{block}")


if __name__ == "__main__":
    queue, name = sys.argv[1:]
    if queue not in app.amqp.queues:
        print("UNREGISTERED QUEUE", flush=True)
        sys.exit(2)
    app.worker_main(
        [
            "worker",
            "-Q",
            queue,
            "--pool=solo",
            "--concurrency=1",
            "--without-mingle",
            "--without-gossip",
            "--loglevel=INFO",
            "--hostname",
            name,
        ]
    )
