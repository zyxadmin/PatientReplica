"""Persistence for one exclusively claimed first import. No transaction owns a file read."""

from datetime import UTC, datetime
from typing import cast

from sqlalchemy import Table, func, insert, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

# Standalone Celery processes do not import the HTTP router that registers this FK target.
from app.modules.medical_institutions.model import MedicalInstitution as MedicalInstitution
from app.modules.ods.model import Batch, ImportErrorRow, ImportTask, RawFile, RawRecord, Sheet


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def claim(db: AsyncSession, task_id: int) -> tuple[RawFile, ImportTask] | None:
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
        or task.task_type
        or task.status
        or file.status
        or file.voided_at
    ):
        return None
    batch.status = file.status = task.status = 1
    task.started_at = now()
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
    return list(await db.scalars(select(Sheet).where(Sheet.file_id == file_id)))
