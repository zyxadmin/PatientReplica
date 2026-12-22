"""Persistence for leased import tasks. No transaction owns a file read."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast
from uuid import uuid4

from sqlalchemy import Table, func, insert, literal_column, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

# Standalone Celery processes do not import the HTTP router that registers this FK target.
from app.modules.medical_institutions.model import MedicalInstitution as MedicalInstitution
from app.modules.ods.model import Batch, ImportErrorRow, ImportTask, RawFile, RawRecord, Sheet
from app.modules.ods.repository import database_now, retry_position


class LostOwnership(Exception):
    """The expired or superseded consumer must leave without reporting an error."""


class Conflict(Exception):
    """The original no longer agrees with an already stored position."""


@dataclass(frozen=True)
class Execution:
    batch_id: int
    file_id: int
    task_id: int
    task_type: int


async def owner(db: AsyncSession, job: Execution) -> ImportTask:
    task = await db.get(ImportTask, job.task_id, with_for_update=True, populate_existing=True)
    if (
        not task
        or task.status != 1
        or task.active_file_id != job.file_id
        or task.file_id != job.file_id
        or task.task_type != job.task_type
        or not task.lease_expires_at
        or task.lease_expires_at <= await database_now(db)
    ):
        raise LostOwnership
    return task


async def renew_locked(db: AsyncSession, job: Execution, duration: timedelta) -> None:
    # owner() acquired the row first. MySQL evaluates UTC_TIMESTAMP at statement
    # start, so lock waiting must finish before the conditional UPDATE begins.
    now = func.utc_timestamp(6)
    deadline = func.timestampadd(literal_column("SECOND"), int(duration.total_seconds()), now)
    connection = await db.connection()
    renewed = await connection.execute(
        update(ImportTask)
        .where(
            ImportTask.id == job.task_id,
            ImportTask.status == 1,
            ImportTask.file_id == job.file_id,
            ImportTask.active_file_id == job.file_id,
            ImportTask.task_type == job.task_type,
            ImportTask.lease_expires_at > now,
        )
        .values(lease_expires_at=deadline)
    )
    if renewed.rowcount != 1:
        raise LostOwnership


async def writing(db: AsyncSession, job: Execution) -> tuple[Batch, RawFile, ImportTask]:
    # Take the parents before child inserts (including their MySQL FK checks).
    batch = await db.get(Batch, job.batch_id, with_for_update=True)
    file = await db.get(RawFile, job.file_id, with_for_update=True)
    if not batch or not file or file.batch_id != job.batch_id or file.voided_at or file.status != 1:
        raise LostOwnership
    return batch, file, await owner(db, job)


async def check_deadline(db: AsyncSession, task: ImportTask) -> None:
    # The row stays locked through COMMIT. Roll back a write that took too long.
    await db.flush()
    if not task.lease_expires_at or task.lease_expires_at <= await database_now(db):
        raise LostOwnership


async def lock_waiting(db: AsyncSession, task_id: int) -> tuple[Batch, RawFile, ImportTask] | None:
    """All contenders lock batch, file and task in that order and recheck current rows."""
    location = (
        await db.execute(
            select(RawFile.batch_id, RawFile.id).join(ImportTask).where(ImportTask.id == task_id)
        )
    ).one_or_none()
    if location is None:
        return None
    batch = await db.get(Batch, location.batch_id, with_for_update=True)
    file = await db.get(RawFile, location.id, with_for_update=True)
    task = await db.get(ImportTask, task_id, with_for_update=True)
    if (
        not batch
        or not file
        or not task
        or task.active_file_id != file.id
        or task.file_id != file.id
        or (task.task_type != 0 and task.parent_task_id is None)
        or (task.task_type == 1 and (not file.scan_complete or not task.total_rows))
        or task.status
        or file.status
        or file.voided_at
    ):
        return None
    return batch, file, task


async def claim(
    db: AsyncSession, task_id: int, duration: timedelta
) -> tuple[RawFile, ImportTask] | None:
    locked = await lock_waiting(db, task_id)
    if locked is None:
        return None
    batch, file, task = locked
    batch.status = file.status = task.status = 1
    task.next_dispatch_at = None
    task.started_at = await database_now(db)
    task.lease_expires_at = task.started_at + duration
    return file, task


async def write(db: AsyncSession, rows: list[dict[str, object]]) -> set[int]:
    """Isolate only deterministic, row-local data faults. Propagate infrastructure errors."""
    try:
        async with db.begin_nested():
            await db.execute(insert(cast(Table, RawRecord.__table__)), rows)
        return set()
    except DBAPIError as exc:
        if (
            not exc.orig
            or not exc.orig.args
            or exc.orig.args[0] not in (1264, 1292, 1366, 1406, 3819)
        ):
            raise
        if len(rows) == 1:
            return {int(str(rows[0]["row_no"]))}
        mid = len(rows) // 2
        return await write(db, rows[:mid]) | await write(db, rows[mid:])


async def reconcile(db: AsyncSession, sheet: Sheet) -> None:
    sheet.success_rows = (
        await db.scalar(
            select(func.count()).select_from(RawRecord).where(RawRecord.sheet_id == sheet.id)
        )
        or 0
    )
    sheet.failed_rows = (
        await db.scalar(
            select(func.count(ImportErrorRow.open_row_no)).where(
                ImportErrorRow.sheet_id == sheet.id
            )
        )
        or 0
    )
    sheet.total_rows = sheet.success_rows + sheet.failed_rows


async def locked_batch(db: AsyncSession, batch_id: int) -> tuple[Batch, list[RawFile]]:
    batch = await db.get(Batch, batch_id, with_for_update=True)
    assert batch
    files = await db.scalars(
        select(RawFile)
        .where(RawFile.batch_id == batch_id, RawFile.voided_at.is_(None))
        .order_by(RawFile.id)
        .with_for_update()
    )
    return batch, list(files)


async def all_sheets(db: AsyncSession, file_id: int) -> list[Sheet]:
    return list(
        await db.scalars(
            select(Sheet).where(Sheet.file_id == file_id).order_by(Sheet.sheet_no).with_for_update()
        )
    )


async def expired(
    db: AsyncSession, cutoff: datetime, after: tuple[datetime, int] | None, limit: int
) -> list[tuple[datetime, int, int, int]]:
    lease = ImportTask.lease_expires_at
    key = ImportTask.id
    stmt = (
        select(lease, key, RawFile.batch_id, RawFile.id)
        .join(RawFile, RawFile.id == ImportTask.file_id)
        .where(
            ImportTask.status == 1,
            lease <= cutoff,
            RawFile.voided_at.is_(None),
        )
    )
    if after:
        stmt = stmt.where((lease > after[0]) | ((lease == after[0]) & (key > after[1])))
    return [
        (at, tid, bid, fid)
        for at, tid, bid, fid in (await db.execute(stmt.order_by(lease, key).limit(limit)))
        if at is not None
    ]


async def remaining(db: AsyncSession, task: ImportTask) -> bool:
    # Only a human action starts a new budget. Never use the new message ID as a counter.
    hops = 0
    while task.task_type in (1, 2) and task.triggered_by is None:
        hops += 1
        if hops >= 3 or task.parent_task_id is None:
            return False
        parent = await db.get(ImportTask, task.parent_task_id)
        if not parent or parent.file_id != task.file_id or parent.id >= task.id:
            return False
        task = parent
    return True


async def enqueue_successor(
    db: AsyncSession,
    file: RawFile,
    parent: ImportTask,
    actor: int | None,
    *,
    targets: int | None = None,
) -> int:
    if parent.file_id != file.id or parent.status < 2 or file.voided_at or targets == 0:
        raise LostOwnership
    file.status = 0
    await db.flush()  # release the generated active_file_id before inserting a successor
    now = await database_now(db)
    new = ImportTask(
        file_id=file.id,
        task_type=2 if targets is None else 1,
        total_rows=targets,
        retry_count=0 if targets is None else parent.retry_count + int(actor is not None),
        parent_task_id=parent.id,
        celery_task_id=uuid4().hex,
        triggered_by=actor,
        created_at=now,
        updated_at=now,
        next_dispatch_at=now,
    )
    db.add(new)
    await db.flush()
    return new.id


async def latest(db: AsyncSession, fid: int, *, lock: bool = False) -> ImportTask | None:
    stmt = (
        select(ImportTask).where(ImportTask.file_id == fid).order_by(ImportTask.id.desc()).limit(1)
    )
    return (await db.scalars(stmt.with_for_update() if lock else stmt)).first()


async def issues(db: AsyncSession, fid: int, *, lock: bool = True) -> list[ImportErrorRow]:
    stmt = select(ImportErrorRow).where(
        ImportErrorRow.file_id == fid,
        ImportErrorRow.status == 0,
        ImportErrorRow.severity == 1,
        ImportErrorRow.error_level < 3,
    )
    return list(await db.scalars(stmt.with_for_update() if lock else stmt))


@dataclass(frozen=True)
class LockedDetails:
    sheets: list[Sheet]
    issues: list[ImportErrorRow]


async def lock_details(db: AsyncSession, fid: int) -> LockedDetails:
    """After batch, files and task, acquire sheets in order before error rows."""
    sheets = await all_sheets(db, fid)
    return LockedDetails(sheets, await issues(db, fid))


async def read_details(db: AsyncSession, fid: int) -> LockedDetails:
    sheets = await db.scalars(select(Sheet).where(Sheet.file_id == fid).order_by(Sheet.sheet_no))
    return LockedDetails(list(sheets), await issues(db, fid, lock=False))


async def retry_files(
    db: AsyncSession, ids: set[int]
) -> list[tuple[RawFile, ImportTask, set[str]]]:
    """Check the files on one page of issues in bulk, without locking or loading all rows."""
    latest_id = (
        select(func.max(ImportTask.id))
        .where(ImportTask.file_id == RawFile.id)
        .correlate(RawFile)
        .scalar_subquery()
    )
    files = await db.execute(
        select(RawFile, ImportTask)
        .join(ImportTask, ImportTask.id == latest_id)
        .where(RawFile.id.in_(ids))
    )
    e = ImportErrorRow
    codes: dict[int, set[str]] = {}
    for fid, code in await db.execute(
        select(e.file_id, e.error_code).where(
            e.file_id.in_(ids), e.error_level < 3, e.status == 0, e.severity == 1
        )
    ):
        codes.setdefault(fid, set()).add(code)
    return [(f, t, codes.get(f.id, set())) for f, t in files]


async def target_rows(db: AsyncSession, sid: int, after: int, size: int) -> list[int]:
    e = ImportErrorRow
    return list(
        await db.scalars(
            select(e.row_no)
            .join(Sheet, Sheet.id == e.sheet_id)
            .where(e.sheet_id == sid, e.row_no > after, retry_position())
            .order_by(e.row_no)
            .limit(size)
        )
    )


async def dictionary_write_failed(
    db: AsyncSession, fid: int, details: LockedDetails, *, lock: bool = True
) -> bool:
    ids = [s.id for s in details.sheets if s.sheet_type == "DICTIONARY"]
    if not ids:
        return False
    query = (
        select(ImportErrorRow.id)
        .where(
            ImportErrorRow.sheet_id.in_(ids),
            ImportErrorRow.file_id == fid,
            ImportErrorRow.open_row_no.is_not(None),
            ImportErrorRow.error_code == "ROW_WRITE_FAILED",
        )
        .limit(1)
    )
    return await db.scalar(query.with_for_update() if lock else query) is not None


async def resolutions_match(db: AsyncSession, tid: int, sid: int, expected: dict[int, int]) -> bool:
    if not expected:
        return True
    e = ImportErrorRow
    resolved = await db.execute(
        select(e.row_no, e.id)
        .where(
            e.sheet_id == sid,
            e.id.in_(expected.values()),
            e.status == 1,
            e.resolved_task_id == tid,
            e.resolved_at.is_not(None),
        )
        .with_for_update()
    )
    return {n: eid for n, eid in resolved} == expected


async def block(
    db: AsyncSession, sid: int, after: int, end: int, *, targets: set[int] | None = None
) -> tuple[dict[int, RawRecord], list[ImportErrorRow]]:
    record_range = (
        RawRecord.row_no.in_(targets)
        if targets is not None
        else RawRecord.row_no.between(after + 1, end)
    )
    error_range = (
        ImportErrorRow.row_no.in_(targets)
        if targets is not None
        else ImportErrorRow.row_no.between(after + 1, end)
    )
    data = await db.scalars(
        select(RawRecord).where(RawRecord.sheet_id == sid, record_range).with_for_update()
    )
    errors = await db.scalars(
        select(ImportErrorRow)
        .where(
            ImportErrorRow.sheet_id == sid,
            ImportErrorRow.error_level == 3,
            ImportErrorRow.status == 0,
            error_range,
        )
        .with_for_update()
    )
    return {r.row_no: r for r in data}, list(errors)
