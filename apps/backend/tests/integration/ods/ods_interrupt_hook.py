"""Child-only barriers. Loaded as sitecustomize from an isolated test directory."""

import hashlib
import os
import time
from pathlib import Path

from sqlalchemy import Engine, event
from sqlalchemy.dialects.mysql.asyncmy import MySQLDialect_asyncmy
from sqlalchemy.exc import SQLAlchemyError

from app.modules.ods import workbook

assert os.environ["APP_ENV"] == "test" and os.environ["MYSQL_DATABASE"].startswith("test_")
assert os.environ["PR_BROKER_HOST"] == os.environ["MYSQL_HOST"] == "127.0.0.1"
ROOT = Path(os.environ["TEST_BARRIER"])
assert ROOT.parent == Path.cwd()
MODE = ROOT.name.split("@")[0]
REAL_COMMIT = MySQLDialect_asyncmy.do_commit
DIGEST = hashlib.file_digest
ELEMENTS = workbook.elements


def stop(point):
    if MODE != point or (ROOT / "seen").exists():
        return
    (ROOT / "seen").touch()
    until = time.monotonic() + 155
    last_pulse = 0
    while not (ROOT / "release").exists():
        if point == "prescan" and time.monotonic() - last_pulse >= 1:
            (ROOT / "alive").touch()
            last_pulse = time.monotonic()
        if time.monotonic() > until:
            (ROOT / "timeout").touch()
            raise TimeoutError("test barrier")
        time.sleep(0.04)
    if point == "late-error":
        raise OSError("private-marker")


def digest(*args, **kwargs):
    stop("digest")
    return DIGEST(*args, **kwargs)


def elements(book, path, tags):
    source = ELEMENTS(book, path, tags)
    if path != "xl/worksheets/sheet1.xml" or "row" not in tags:
        yield from source
        return
    slow = MODE == "progress" and not (ROOT / "reading").exists()
    if slow:
        (ROOT / "reading").touch()
    for pos, item in enumerate(source):
        stop("prescan")
        if MODE == "read-fault" and (ROOT / "committed").exists():
            stop("read-fault")
            raise OSError("private-marker")
        if slow and pos < 120:
            time.sleep(1)
            (ROOT / f"step-{pos}").touch()
        yield item


@event.listens_for(Engine, "after_cursor_execute")
def observe(conn, cursor, statement, parameters, context, executemany):
    sql = " ".join(statement.lower().replace("`", "").split())
    if MODE in ("lost-block", "rollback-block") and (ROOT / "seen").exists():
        if sql.startswith("select "):
            for table in ("raw_import_task", "raw_data_record", "raw_import_error"):
                if table in sql:
                    (ROOT / table).touch()
        elif sql.startswith(("update raw_", "insert into raw_", "delete from raw_")):
            if not all(
                (ROOT / table).exists()
                for table in ("raw_import_task", "raw_data_record", "raw_import_error")
            ):
                (ROOT / "unverified").touch()
    if sql.startswith("update raw_import_task set"):
        if "finished_at" in sql:
            conn.info["stage"] = "finish"
        elif "started_at" in sql:
            conn.info["stage"] = "claim"
    if sql.startswith("insert into raw_data_record"):
        if '"000008"' in str(parameters):
            conn.info["stage"] = "last"
        elif '"000007"' in str(parameters):
            conn.info["stage"] = "block"
    if (
        MODE.startswith("reader-")
        and sql.startswith("select ")
        and (
            "raw_import_task" in sql
            and "lease_expires_at" in sql
            and "for update" not in sql
            and cursor.rowcount == 1
        )
    ):
        stop(MODE)


@event.listens_for(Engine, "rollback")
def reset(conn):
    conn.info.pop("stage", None)


def commit(dialect, connection):
    stage = connection.info.pop("stage", None)
    if stage:
        stop("before-" + stage)
    if MODE == "rollback-block" and stage == "block" and not (ROOT / "seen").exists():
        dialect.do_rollback(connection)
        (ROOT / "seen").touch()
        raise SQLAlchemyError("commit reply lost")
    REAL_COMMIT(dialect, connection)
    if stage:
        stop("after-" + stage)
        if stage == "block":
            if MODE == "read-fault":
                (ROOT / "committed").touch()
            stop("late-error")
        if MODE == "lost-" + stage and not (ROOT / "seen").exists():
            (ROOT / "seen").touch()
            raise SQLAlchemyError("commit reply lost")


MySQLDialect_asyncmy.do_commit = commit
hashlib.file_digest = digest
workbook.elements = elements
(ROOT / "installed").touch()
