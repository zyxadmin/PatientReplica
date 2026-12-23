"""Database-only operations; callers own the session and transaction."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    RowMapping,
    Select,
    and_,
    case,
    cast,
    func,
    literal_column,
    select,
    true,
)
from sqlalchemy.dialects.mysql import BINARY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from app.modules.medical_institutions.model import MedicalInstitution
from app.modules.ods import schema as s
from app.modules.ods.model import Batch, ImportErrorRow, ImportTask, RawFile, RawRecord, Sheet
from app.modules.ods.storage import Part


async def previous(db: AsyncSession, uid: int, key: str) -> Batch | None:
    rows = await db.scalars(select(Batch).where(Batch.created_by == uid, Batch.key_hash == key))
    return rows.one_or_none()


async def originals(db: AsyncSession, org: int, ids: set[int]) -> list[RawFile]:
    rows = await db.scalars(
        select(RawFile).where(RawFile.institution_id == org, RawFile.id.in_(ids))
    )
    return list(rows)


async def existing(db: AsyncSession, org: int, digests: set[str]) -> dict[str, RawFile]:
    if not digests:
        return {}
    rows = await db.scalars(
        select(RawFile).where(RawFile.institution_id == org, RawFile.active_hash.in_(digests))
    )
    return {f.file_hash: f for f in rows}


async def database_now(db: AsyncSession) -> datetime:
    return (await db.execute(select(literal_column("UTC_TIMESTAMP(6)", DateTime())))).scalar_one()


async def due_tasks(
    db: AsyncSession, cutoff: datetime, after: tuple[datetime, int] | None, limit: int
) -> list[tuple[datetime, int]]:
    deadline = ImportTask.next_dispatch_at
    key = ImportTask.id
    query = select(deadline, key).where(ImportTask.status == 0, deadline <= cutoff)
    if after:
        query = query.where((deadline > after[0]) | ((deadline == after[0]) & (key > after[1])))
    page = await db.execute(query.order_by(deadline, key).limit(limit))
    return [(at, tid) for at, tid in page if at is not None]


async def overdue_between_checks(
    db: AsyncSession,
    cutoff: datetime,
    threshold: datetime,
    since: datetime | None,
    after: int,
    limit: int,
) -> list[RowMapping]:
    """A long backoff must not postpone the five-minute warning. Due rows log under lock."""
    query = (
        select(
            ImportTask.id.label("task_id"),
            ImportTask.file_id,
            RawFile.batch_id,
            ImportTask.dispatch_attempts.label("attempt"),
            ImportTask.created_at,
        )
        .join(RawFile)
        .where(
            ImportTask.status == 0,
            ImportTask.next_dispatch_at > cutoff,
            ImportTask.created_at <= threshold,
            ImportTask.id > after,
            RawFile.voided_at.is_(None),
        )
    )
    if since is not None:
        query = query.where(ImportTask.created_at > since)
    result = await db.execute(query.order_by(ImportTask.id).limit(limit))
    return list(result.mappings())


async def create_batch(
    db: AsyncSession, fields: s.UploadMetadata, uid: int, key: str, fingerprint: str, count: int
) -> Batch:
    now = await database_now(db)
    row = Batch(
        batch_no="B" + uuid4().hex,
        institution_id=int(fields.institution_id),
        batch_name=fields.batch_name,
        remark=fields.remark,
        data_start_date=fields.data_start_date,
        data_end_date=fields.data_end_date,
        created_by=uid,
        created_at=now,
        updated_at=now,
        key_hash=key,
        request_hash=fingerprint,
        receipt={},
        file_count=count,
    )
    db.add(row)
    await db.flush()
    return row


async def add_file(
    db: AsyncSession, batch: Batch, part: Part, *, schedule: bool
) -> tuple[RawFile, ImportTask]:
    row = RawFile(
        batch_id=batch.id,
        institution_id=batch.institution_id,
        file_name=part.name,
        file_type=part.kind,
        file_hash=part.digest,
        file_size=part.size,
        file_path=uuid4().hex + "." + part.kind.lower(),
        uploaded_by=batch.created_by,
        created_at=batch.created_at,
        updated_at=batch.created_at,
    )
    db.add(row)
    await db.flush()
    job = ImportTask(
        file_id=row.id,
        celery_task_id=uuid4().hex,
        triggered_by=batch.created_by,
        next_dispatch_at=batch.created_at if schedule else None,
        created_at=batch.created_at,
        updated_at=batch.created_at,
    )
    db.add(job)
    await db.flush()
    return row, job


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


async def summary(db: AsyncSession) -> RowMapping:
    active = RawFile.voided_at.is_(None)
    totals = (
        select(
            func.count(func.distinct(RawFile.institution_id)).label("institution_count"),
            func.count(func.distinct(RawFile.batch_id)).label("batch_count"),
            func.count().label("file_count"),
            func.coalesce(func.sum(RawFile.total_rows), 0).label("total_rows"),
            func.coalesce(func.sum(RawFile.success_rows), 0).label("success_rows"),
            func.coalesce(func.sum(RawFile.failed_rows), 0).label("failed_rows"),
        )
        .select_from(RawFile)
        .where(active)
        .subquery()
    )
    tasks = (
        select(
            func.count(case((ImportTask.status == 0, 1))).label("waiting_task_count"),
            func.count(case((ImportTask.status == 1, 1))).label("running_task_count"),
        )
        .select_from(ImportTask)
        .join(RawFile)
        .where(active, ImportTask.status.in_([0, 1]))
        .subquery()
    )
    sheets = (
        select(func.count())
        .select_from(Sheet)
        .join(RawFile)
        .where(active, Sheet.sheet_type == "BUSINESS")
        .scalar_subquery()
    )
    warnings = (
        select(func.count())
        .select_from(ImportErrorRow)
        .join(RawFile)
        .where(active, ImportErrorRow.severity == 2, ImportErrorRow.status == 0)
        .scalar_subquery()
    )
    stmt = select(
        totals, tasks, sheets.label("business_sheet_count"), warnings.label("warning_count")
    ).join_from(totals, tasks, true())
    return (await db.execute(stmt)).mappings().one()


_BATCH = (
    Batch.id,
    Batch.batch_no,
    Batch.batch_name,
    Batch.institution_id,
    MedicalInstitution.institution_name,
    Batch.data_start_date,
    Batch.data_end_date,
    Batch.file_count,
    Batch.status,
    Batch.created_at,
    Batch.total_rows,
    Batch.success_rows,
    Batch.failed_rows,
)
_FILE = (
    RawFile.id,
    RawFile.batch_id,
    RawFile.file_name,
    RawFile.file_type,
    RawFile.file_size,
    RawFile.sheet_count,
    RawFile.status,
    RawFile.scan_complete,
    RawFile.voided_at,
    RawFile.created_at,
    RawFile.total_rows,
    RawFile.success_rows,
    RawFile.failed_rows,
)
_TASK = (
    ImportTask.id,
    ImportTask.file_id,
    ImportTask.parent_task_id,
    ImportTask.task_type,
    ImportTask.retry_count,
    ImportTask.status,
    ImportTask.scan_complete,
    ImportTask.total_rows,
    ImportTask.success_rows,
    ImportTask.failed_rows,
    ImportTask.current_sheet_name,
    ImportTask.started_at,
    ImportTask.finished_at,
    ImportTask.next_dispatch_at,
    ImportTask.dispatch_attempts,
    ImportTask.triggered_by,
    ImportTask.created_at,
)


async def _page[T: tuple[object, ...]](
    db: AsyncSession, stmt: Select[T], query: s.PageQuery
) -> tuple[int, list[RowMapping]]:
    count = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = await db.scalar(count) or 0
    offset = (query.page - 1) * query.page_size
    if offset >= total:
        return total, []
    result = await db.execute(stmt.offset(offset).limit(query.page_size))
    return total, list(result.mappings())


async def institution_options(
    db: AsyncSession, q: s.InstitutionOptionQuery
) -> tuple[int, list[RowMapping]]:
    org = MedicalInstitution
    stmt = select(org.id, org.institution_name)
    if q.purpose == "upload":
        stmt = stmt.where(org.status == 1)
    if q.institution_name:
        stmt = stmt.where(org.institution_name.contains(q.institution_name, autoescape=True))
    return await _page(db, stmt.order_by(org.id.desc()), q)


async def batches(db: AsyncSession, q: s.BatchQuery) -> tuple[int, list[RowMapping]]:
    filters: list[ColumnElement[bool]] = []
    if q.batch_no is not None:
        filters.append(Batch.batch_no == q.batch_no)
    if q.batch_name is not None:
        filters.append(Batch.batch_name.contains(q.batch_name, autoescape=True))
    if q.institution_id is not None:
        filters.append(Batch.institution_id == int(q.institution_id))
    if q.status is not None:
        filters.append(Batch.status == q.status)
    if q.created_at_start:
        filters.append(Batch.created_at >= _utc(q.created_at_start))
    if q.created_at_end:
        filters.append(Batch.created_at < _utc(q.created_at_end))
    if q.data_start_date or q.data_end_date:
        filters.append(Batch.data_start_date.is_not(None) | Batch.data_end_date.is_not(None))
    if q.data_start_date:
        filters.append(Batch.data_end_date.is_(None) | (Batch.data_end_date >= q.data_start_date))
    if q.data_end_date:
        filters.append(Batch.data_start_date.is_(None) | (Batch.data_start_date <= q.data_end_date))
    stmt = (
        select(*_BATCH)
        .join(MedicalInstitution)
        .where(*filters)
        .order_by(Batch.created_at.desc(), Batch.id.desc())
    )
    return await _page(db, stmt, q)


async def void_batch_id(db: AsyncSession, target: int, *, whole_batch: bool) -> int | None:
    # Resolve only the immutable parent ID. Eligibility is checked under the batch lock.
    if whole_batch:
        stmt = select(Batch.id).where(Batch.id == target)
    else:
        stmt = select(RawFile.batch_id).where(RawFile.id == target)
    return (await db.scalars(stmt)).one_or_none()


async def has_active_task(db: AsyncSession, files: list[RawFile]) -> bool:
    # A locking read sees a retry committed while we waited for the batch.
    stmt = (
        select(ImportTask.id)
        .where(ImportTask.active_file_id.in_([f.id for f in files]))
        .limit(1)
        .with_for_update()
    )
    return await db.scalar(stmt) is not None


async def batch(db: AsyncSession, id_: int) -> RowMapping | None:
    stmt = (
        select(*_BATCH, Batch.remark, Batch.created_by, Batch.updated_at)
        .join(MedicalInstitution)
        .where(Batch.id == id_)
    )
    return (await db.execute(stmt)).mappings().one_or_none()


async def files(db: AsyncSession, id_: int, q: s.PageQuery) -> tuple[int, list[RowMapping]] | None:
    if await db.scalar(select(Batch.id).where(Batch.id == id_)) is None:
        return None
    stmt = select(*_FILE).where(RawFile.batch_id == id_).order_by(RawFile.id)
    return await _page(db, stmt, q)


async def file(db: AsyncSession, id_: int) -> RowMapping | None:
    stmt = select(
        *_FILE,
        RawFile.institution_id,
        RawFile.file_hash,
        RawFile.uploaded_by,
        RawFile.voided_by,
        RawFile.void_reason,
        RawFile.updated_at,
    ).where(RawFile.id == id_)
    return (await db.execute(stmt)).mappings().one_or_none()


async def tasks(db: AsyncSession, id_: int, q: s.PageQuery) -> tuple[int, list[RowMapping]] | None:
    if await db.scalar(select(RawFile.id).where(RawFile.id == id_)) is None:
        return None
    stmt = select(*_TASK).where(ImportTask.file_id == id_).order_by(ImportTask.id.desc())
    return await _page(db, stmt, q)


async def task(db: AsyncSession, id_: int) -> RowMapping | None:
    return (await db.execute(select(*_TASK).where(ImportTask.id == id_))).mappings().one_or_none()


async def sheets(
    db: AsyncSession, file_id: int, q: s.PageQuery
) -> tuple[int, list[RowMapping]] | None:
    if await db.get(RawFile, file_id) is None:
        return None
    stmt = select(Sheet.__table__).where(Sheet.file_id == file_id).order_by(Sheet.sheet_no)
    return await _page(db, stmt, q)


async def sheet(db: AsyncSession, id_: int) -> Sheet | None:
    return await db.get(Sheet, id_)


async def dictionary_sheet(db: AsyncSession, file_id: int) -> Sheet | None:
    return (
        await db.scalars(
            select(Sheet).where(Sheet.file_id == file_id, Sheet.sheet_type == "DICTIONARY")
        )
    ).first()


def _rows(sheet_id: int) -> Select[tuple[int, int, list[str | None]]]:
    return (
        select(RawRecord.id, RawRecord.row_no, RawRecord.raw_data)
        .where(RawRecord.sheet_id == sheet_id)
        .order_by(RawRecord.row_no)
    )


async def dictionary(db: AsyncSession, id_: int, q: s.PageQuery) -> tuple[int, list[RowMapping]]:
    return await _page(db, _rows(id_), q)


async def rows(db: AsyncSession, id_: int, start: int, limit: int) -> list[RowMapping]:
    stmt = _rows(id_).where(RawRecord.row_no >= start).limit(limit)
    return list((await db.execute(stmt)).mappings())


async def business_sheets(db: AsyncSession, file_id: int) -> list[Sheet]:
    stmt = select(Sheet).where(Sheet.file_id == file_id, Sheet.sheet_type == "BUSINESS")
    return list(await db.scalars(stmt.order_by(Sheet.sheet_no)))


def _patient_match(file: RawFile, paths: dict[int, str], number: str) -> ColumnElement[bool]:
    # Paths are generated exclusively from stored column positions. Compare bytes:
    # MySQL string collations can otherwise equate values differing by trailing spaces.
    path = case(paths, value=RawRecord.sheet_id) if len(paths) > 1 else next(iter(paths.values()))
    cell = func.json_extract(RawRecord.raw_data, path)
    return and_(
        RawRecord.file_id == file.id,
        RawRecord.batch_id == file.batch_id,
        RawRecord.sheet_id.in_(paths.keys()),
        func.json_type(cell) == "STRING",
        cast(func.json_unquote(cell), BINARY) == number.encode(),
    )


async def patient_counts(
    db: AsyncSession, file: RawFile, positions: dict[int, int], number: str
) -> dict[int, int]:
    if not positions:
        return {}
    paths = {sid: f"$[{index}]" for sid, index in positions.items()}
    stmt = (
        select(RawRecord.sheet_id, func.count())
        .where(_patient_match(file, paths, number))
        .group_by(RawRecord.sheet_id)
    )
    return {sid: count for sid, count in await db.execute(stmt)}


async def patient_rows(
    db: AsyncSession, file: RawFile, sid: int, index: int, number: str, start: int, limit: int
) -> list[RowMapping]:
    match = _patient_match(file, {sid: f"$[{index}]"}, number)
    stmt = _rows(sid).where(match, RawRecord.row_no >= start).limit(limit)
    return list((await db.execute(stmt)).mappings())


async def links(db: AsyncSession, sheet: Sheet) -> dict[int, int]:
    dictionary = await dictionary_sheet(db, sheet.file_id)
    if not dictionary or not dictionary.headers:
        return {}
    from app.modules.ods.layout import headings

    columns = headings(dictionary.headers[0])
    if "所属工作表" not in columns or "列序号" not in columns:
        return {}
    data = RawRecord.raw_data
    stmt = select(RawRecord.row_no, data[columns.index("列序号")].as_string()).where(
        RawRecord.sheet_id == dictionary.id,
        data[columns.index("所属工作表")].as_string() == sheet.sheet_name,
    )
    return {
        int(col): n
        for n, col in await db.execute(stmt)
        if col and len(col) <= 5 and col.isdecimal()
    }


def retry_position() -> ColumnElement[bool]:
    """One open technical error per valid business sheet and physical row."""
    e = ImportErrorRow
    invalid = aliased(ImportErrorRow)
    blocked = (
        select(invalid.id)
        .where(
            invalid.sheet_id == Sheet.id,
            invalid.status == 0,
            invalid.severity == 1,
            invalid.error_level == 2,
        )
        .correlate(Sheet)
        .exists()
    )
    return (
        e.open_row_no.is_not(None)
        & (e.error_code == "ROW_WRITE_FAILED")
        & (e.error_stage == "WRITE")
        & e.resolved_task_id.is_(None)
        & e.resolved_at.is_(None)
        & (Sheet.file_id == e.file_id)
        & (Sheet.sheet_type == "BUSINESS")
        & (Sheet.scan_complete == 1)
        & ~blocked
    )


async def retry_count(db: AsyncSession, fid: int) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(ImportErrorRow)
            .join(Sheet, Sheet.id == ImportErrorRow.sheet_id)
            .where(ImportErrorRow.file_id == fid, retry_position())
        )
        or 0
    )


def _issues() -> Select[tuple[object, ...]]:
    return (
        select(
            ImportErrorRow.__table__,
            RawFile.batch_id,
            Sheet.sheet_name,
            retry_position().label("retryable"),
        )
        .select_from(ImportErrorRow)
        .join(RawFile, RawFile.id == ImportErrorRow.file_id)
        .outerjoin(Sheet, Sheet.id == ImportErrorRow.sheet_id)
    )


async def issues(db: AsyncSession, q: s.ImportErrorQuery) -> tuple[int, list[RowMapping]]:
    stmt = _issues()
    for name in (
        "batch_id",
        "file_id",
        "task_id",
        "sheet_id",
        "error_level",
        "severity",
        "status",
        "error_code",
    ):
        value = getattr(q, name)
        if value is not None:
            column = RawFile.batch_id if name == "batch_id" else getattr(ImportErrorRow, name)
            stmt = stmt.where(column == (int(value) if name.endswith("_id") else value))
    return await _page(db, stmt.order_by(ImportErrorRow.id), q)


async def issue(db: AsyncSession, id_: int) -> RowMapping | None:
    return (await db.execute(_issues().where(ImportErrorRow.id == id_))).mappings().one_or_none()
