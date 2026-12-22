"""Independent ODS dispatcher. Use --once for one bounded snapshot of due work."""

import argparse
import asyncio
import logging
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import DatabaseSettings
from app.core.logging import JsonFormatter, logger
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.ods import dispatch_service, import_repository, import_service, repository
from app.modules.ods.model import ImportTask

INTERVAL = 15
PAGE_SIZE = 100


class RecoverySettings(DatabaseSettings):
    ods_dispatch_enabled: bool = False


async def take_over(
    sessions: async_sessionmaker[AsyncSession], tid: int, bid: int, fid: int
) -> bool:
    fields = {"task_id": str(tid), "file_id": str(fid), "batch_id": str(bid)}
    try:
        async with sessions.begin() as db:
            batch, files = await import_repository.locked_batch(db, bid)
            file = next((item for item in files if item.id == fid), None)
            if not file or file.status != 1:
                return True
            task = await db.get(ImportTask, tid, with_for_update=True)
            if (
                not task
                or task.file_id != fid
                or task.active_file_id != fid
                or task.status != 1
                or not task.lease_expires_at
                or task.lease_expires_at > await repository.database_now(db)
            ):
                return True
            details = await import_repository.lock_details(db, fid)
            blocked = import_service.rescan_blocked(details)
            targets = None
            complete = False
            if task.task_type == 1:
                targets = await repository.retry_count(db, fid)
                complete = import_service.retry_complete(task, targets)
                blocked = (
                    blocked
                    or not file.scan_complete
                    or (
                        not complete
                        and (not targets or targets != (task.total_rows or 0) - task.success_rows)
                    )
                )
            resume = not complete and not blocked and await import_repository.remaining(db, task)
            await import_service.terminate(
                db,
                file,
                task,
                complete and not blocked,
                None if complete or resume or blocked else "EXECUTION_EXHAUSTED",
                locked=details,
            )
            successor = (
                await import_repository.enqueue_successor(db, file, task, None, targets=targets)
                if resume
                else None
            )
            import_service.summarize(batch, files)
    except Exception:
        logger.error("ods_takeover_unconfirmed", extra={"fields": fields})
        return False
    if successor is None:
        if complete and not blocked:
            logger.info("ods_retry_completed", extra={"fields": fields})
            return True
        event = "ods_execution_blocked" if blocked else "ods_execution_exhausted"
        logger.warning(event, extra={"fields": fields})
        return True
    logger.warning(
        "ods_execution_resumed", extra={"fields": fields | {"successor_id": str(successor)}}
    )
    return await dispatch_service.deliver(sessions, successor, initial=True)


async def scan(
    sessions: async_sessionmaker[AsyncSession], stop: asyncio.Event, previous: datetime | None
) -> tuple[bool, datetime]:
    async with sessions() as db:
        cutoff = await repository.database_now(db)
    threshold = cutoff - dispatch_service.ALERT
    since = previous - dispatch_service.ALERT if previous else None
    cursor = 0
    while not stop.is_set():
        async with sessions() as db:
            warnings = await repository.overdue_between_checks(
                db, cutoff, threshold, since, cursor, PAGE_SIZE
            )
        for row in warnings:
            cursor = row["task_id"]
            logger.warning(
                "ods_waiting_overdue",
                extra={
                    "fields": {
                        "task_id": str(cursor),
                        "file_id": str(row["file_id"]),
                        "batch_id": str(row["batch_id"]),
                        "attempt": row["attempt"],
                        "waiting_seconds": int((cutoff - row["created_at"]).total_seconds()),
                    }
                },
            )
        if len(warnings) < PAGE_SIZE:
            break
    after: tuple[datetime, int] | None = None
    checked = 0
    healthy = True
    while not stop.is_set():
        async with sessions() as db:
            page = await repository.due_tasks(db, cutoff, after, PAGE_SIZE)
        for _, task_id in page:
            if stop.is_set():
                break
            if not await dispatch_service.deliver(sessions, task_id):
                healthy = False
            checked += 1
        if len(page) < PAGE_SIZE:
            break
        after = page[-1]
    after = None
    while not stop.is_set():
        async with sessions() as db:
            expired = await import_repository.expired(db, cutoff, after, PAGE_SIZE)
        for _, tid, bid, fid in expired:
            if stop.is_set():
                break
            if not await take_over(sessions, tid, bid, fid):
                healthy = False
            checked += 1
        if len(expired) < PAGE_SIZE:
            break
        after = expired[-1][:2]
    logger.info("ods_recovery_scan", extra={"fields": {"checked": checked, "healthy": healthy}})
    return healthy, cutoff


async def run(once: bool, heartbeat: Path | None = None) -> int:
    if heartbeat is not None:
        await asyncio.to_thread(heartbeat.unlink, missing_ok=True)
    settings = RecoverySettings()
    if not settings.ods_dispatch_enabled:
        logger.info("ods_recovery_disabled")
        return 0
    if not os.environ.get("PR_BROKER_PASSWORD"):
        logger.error("ods_recovery_broker_unconfigured")
        return 1
    stop = asyncio.Event()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
    engine = create_engine(settings)
    try:
        sessions = session_factory(engine)
        previous = None
        while not stop.is_set():
            try:
                healthy, previous = await scan(sessions, stop, previous)
            except Exception:
                logger.error("ods_recovery_scan_failed")
                healthy = False
            if once:
                return 0 if healthy else 1
            if heartbeat is not None:
                if healthy and not stop.is_set():
                    await asyncio.to_thread(heartbeat.touch, mode=0o600)
                else:
                    await asyncio.to_thread(heartbeat.unlink, missing_ok=True)
            try:
                await asyncio.wait_for(stop.wait(), INTERVAL)
            except TimeoutError:
                pass
        return 0
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument(
        "--heartbeat", action="store_true", help="Mark healthy scans in this container"
    )
    args = parser.parse_args()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        marker = Path.home() / ".ods-recovery" if args.heartbeat else None
        return asyncio.run(run(args.once, marker))
    except Exception:
        logger.error("ods_recovery_unavailable")
        return 1


if __name__ == "__main__":
    sys.exit(main())
