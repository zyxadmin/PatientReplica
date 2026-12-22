"""Reserve in MySQL before contacting RabbitMQ. A reservation survives process exit."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import logger
from app.modules.ods import dispatch, import_repository, repository
from app.modules.ods.import_service import aggregate, summarize
from app.modules.ods.model import ImportTask

BUDGET = 10
BACKOFF = (30, 60, 120, 300, 600, 900)
MAX_WAIT = timedelta(hours=24)
ALERT = timedelta(minutes=5)
RECHECK = timedelta(minutes=15)


@dataclass(frozen=True)
class Reservation:
    task_id: int
    file_id: int
    batch_id: int
    attempt: int
    message_id: str
    deadline: datetime

    def fields(self) -> dict[str, object]:
        return dict(
            task_id=str(self.task_id),
            file_id=str(self.file_id),
            batch_id=str(self.batch_id),
            attempt=self.attempt,
        )


def terminal_reason(
    status: int,
    started: datetime | None,
    finished: datetime | None,
    created: datetime,
    attempts: int,
    triggered_by: int | None,
    task_type: int = 0,
) -> str | None:
    if (
        status != 4
        or started is not None
        or finished is None
        or (triggered_by is None and task_type == 0)
    ):
        return None
    # A crash immediately after admission may leave *zero* publishing attempts.
    if finished - created >= MAX_WAIT:
        return "WAITING_TIMEOUT"
    return "DISPATCH_EXHAUSTED" if attempts >= BUDGET else None


@dataclass(frozen=True)
class Expiry:
    batch_id: int
    file_id: int


async def _terminate(db: AsyncSession, task_id: int, candidate: Expiry) -> dict[str, object] | None:
    # The reservation transaction is over. Take the complete aggregation lock
    # set in order, then re-read the deadline: a Worker or a late ACK may win.
    batch, files = await import_repository.locked_batch(db, candidate.batch_id)
    file = next((f for f in files if f.id == candidate.file_id), None)
    if not file or file.status:
        return None
    task = await db.get(ImportTask, task_id, with_for_update=True)
    if not task or task.file_id != file.id or task.status:
        return None
    now = await repository.database_now(db)
    if task.next_dispatch_at is None or task.next_dispatch_at > now:
        return None
    if now - task.created_at < MAX_WAIT and task.dispatch_attempts < BUDGET:
        return None
    task.status = 4
    if task.task_type in (1, 2):
        await aggregate(db, file, task.task_type == 1)
    else:
        file.status = 4
    task.finished_at = now
    task.next_dispatch_at = None
    summarize(batch, files)
    return dict(
        task_id=str(task_id),
        file_id=str(file.id),
        batch_id=str(batch.id),
        attempt=task.dispatch_attempts,
        waiting_seconds=int((now - task.created_at).total_seconds()),
        reason=terminal_reason(
            4, None, now, task.created_at, task.dispatch_attempts, task.triggered_by, task.task_type
        ),
    )


async def _reserve(db: AsyncSession, task_id: int, initial: bool) -> Reservation | Expiry | None:
    locked = await import_repository.lock_waiting(db, task_id)
    if not locked:
        return None
    batch, file, task = locked
    now = await repository.database_now(db)
    if task.next_dispatch_at is None or task.next_dispatch_at > now:
        return None
    if initial and task.dispatch_attempts:
        return None
    deadline = task.created_at + MAX_WAIT
    fields = dict(
        task_id=str(task_id),
        file_id=str(file.id),
        batch_id=str(batch.id),
        attempt=task.dispatch_attempts,
        waiting_seconds=int((now - task.created_at).total_seconds()),
    )
    if now >= task.created_at + ALERT:
        logger.warning("ods_waiting_overdue", extra={"fields": fields})
    if now >= deadline or task.dispatch_attempts >= BUDGET:
        return Expiry(batch.id, file.id)
    if task.last_confirmed_at is not None:
        task.next_dispatch_at = min(now + RECHECK, deadline)
        return None
    delay = BACKOFF[min(task.dispatch_attempts, len(BACKOFF) - 1)]
    task.dispatch_attempts += 1
    task.next_dispatch_at = min(now + timedelta(seconds=delay), deadline)
    return Reservation(
        task_id, file.id, batch.id, task.dispatch_attempts, task.celery_task_id, deadline
    )


async def _confirm(db: AsyncSession, ticket: Reservation) -> None:
    task = await db.get(ImportTask, ticket.task_id, with_for_update=True)
    if not task or task.status != 0 or task.dispatch_attempts != ticket.attempt:
        return
    now = await repository.database_now(db)
    task.last_confirmed_at = now
    delay = RECHECK if ticket.attempt == BUDGET else ALERT
    task.next_dispatch_at = min(now + delay, ticket.deadline)


async def deliver(
    sessions: async_sessionmaker[AsyncSession], task_id: int, *, initial: bool = False
) -> bool:
    """An uncertain commit is never followed by an unreserved send or an inline retry."""
    fields: dict[str, object] = {"task_id": str(task_id)}
    stage = "reserve"
    try:
        async with sessions.begin() as db:
            ticket = await _reserve(db, task_id, initial)
        if ticket is None:
            return True
        if isinstance(ticket, Expiry):
            stage = "terminate"
            fields.update(batch_id=str(ticket.batch_id), file_id=str(ticket.file_id))
            async with sessions.begin() as db:
                ended = await _terminate(db, task_id, ticket)
            if ended is not None:
                logger.warning("ods_waiting_terminated", extra={"fields": ended})
            return True
        fields = ticket.fields()
        stage = "publish"
        await asyncio.to_thread(dispatch.publish, [(str(task_id), ticket.message_id)])
        stage = "confirm"
        async with sessions.begin() as db:
            await _confirm(db, ticket)
        return True
    except Exception as error:
        if stage == "terminate":
            logger.warning(
                "ods_termination_unconfirmed",
                extra={"fields": fields | {"stage": stage, "reason": "unknown"}},
            )
            return False
        reason = dispatch.failure_reason(error) if stage == "publish" else "database"
        logger.warning(
            "ods_dispatch_unconfirmed",
            extra={"fields": fields | {"stage": stage, "reason": reason}},
        )
        return stage == "publish"
