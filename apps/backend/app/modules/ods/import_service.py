"""Claimed Excel imports and resumptions. Never hold a transaction across file reads."""

import asyncio
from collections.abc import Iterator
from contextlib import ExitStack, suppress
from datetime import timedelta
from itertools import batched
from pathlib import Path
from typing import Self
from zipfile import ZipFile

from pydantic import Field, model_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DatabaseSettings
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.ods import import_repository as repo
from app.modules.ods.execution import InvalidOriginal, Progress, Sessions, original
from app.modules.ods.model import Batch, ImportErrorRow, ImportTask, RawFile, Sheet
from app.modules.ods.repository import database_now, retry_count
from app.modules.ods.workbook import ResourceLimit, Row, Tab, Workbook


class ImportSettings(DatabaseSettings):
    # The shared engine uses this setting for socket reads as well as connections.
    # Large INSERT/COMMIT responses may exceed the HTTP service's short deadline.
    db_connect_timeout: int = Field(20, ge=1, le=60)
    ods_storage_root: Path
    ods_batch_rows: int = Field(500, ge=1)
    ods_max_expanded_bytes: int = Field(2**31, ge=1)
    ods_max_shared_strings_bytes: int = Field(64 * 1024**2, ge=1)

    ods_heartbeat_seconds: int = Field(30, ge=1)
    ods_lease_seconds: int = Field(180, ge=3)

    @model_validator(mode="after")
    def validate_lease(self) -> Self:
        if self.ods_lease_seconds <= 2 * self.ods_heartbeat_seconds:
            raise ValueError("Lease must span more than two heartbeat periods")
        return self


def state(ok: int, blocked: bool) -> int:
    if blocked:
        return 3 if ok else 4
    return 2 if ok else 5


def report(
    db: AsyncSession,
    task: ImportTask,
    stage: str,
    code: str,
    message: str,
    sheet: Sheet | None = None,
    row: int | None = None,
    col: int | None = None,
    warning: bool = False,
) -> None:
    db.add(
        ImportErrorRow(
            file_id=task.file_id,
            task_id=task.id,
            sheet_id=sheet.id if sheet else None,
            error_level=3 if row and stage != "HEADER" else (2 if sheet else 1),
            severity=2 if warning else 1,
            error_stage=stage,
            error_code=code,
            error_message=message,
            row_no=row,
            column_no=col,
        )
    )


def warnings_for(row: Row, tab: Tab) -> list[tuple[int, str, str]]:
    result = []
    if tab.patient and not (row.values[tab.patient - 1] or "").strip():
        result.append((tab.patient, "MISSING_PATIENT_ID", "缺少脱敏患者编号"))
    for index, meta in row.meta.items():
        if isinstance(meta, dict) and meta.get("reason"):
            result.append((int(index), str(meta["reason"]), "已保留原值，请核对单元格格式或公式"))
    return result


def counters(task: ImportTask, sheet: Sheet, file: RawFile) -> tuple[int, ...]:
    return (
        task.success_rows,
        task.failed_rows,
        sheet.success_rows,
        sheet.failed_rows,
        sheet.total_rows,
        file.success_rows,
        file.failed_rows,
        file.total_rows,
    )


def add_business(batch: Batch, file: RawFile, good: int, failed: int) -> None:
    # Both parents are locked. Apply only changes to durable business positions.
    for parent in (file, batch):
        parent.success_rows += good
        parent.failed_rows += failed
        parent.total_rows = parent.success_rows + parent.failed_rows


async def resolve(db: AsyncSession, task: ImportTask, issue: ImportErrorRow) -> None:
    issue.status = 1
    issue.resolved_task_id = task.id
    issue.resolved_at = await database_now(db)


async def store(
    sessions: Sessions, job: repo.Execution, sid: int, tab: Tab, rows: tuple[Row, ...], after: int
) -> None:
    # If COMMIT loses its reply, a fresh transaction compares both possible states
    # before attempting another write. Never split a transport failure into bad rows.
    source = {r.number: r for r in rows}
    before: tuple[int, ...] | None = None
    expected: tuple[int, ...] | None = None
    failed: set[int] = set()
    previous_rows: set[int] = set()
    previous_errors: set[int] = set()
    retry = job.task_type == 1
    original_issues: dict[int, int] = {}
    for attempt in range(2):
        committing = False
        try:
            async with sessions.begin() as db:
                batch, file, task = await repo.writing(db, job)
                sheet = await db.get(Sheet, sid, with_for_update=True)
                if not sheet or sheet.file_id != file.id:
                    raise repo.Conflict
                records, errors = (
                    await repo.block(
                        db, sid, after, rows[-1].number, targets=set(source) if retry else None
                    )
                    if (job.task_type or attempt)
                    else ({}, [])
                )
                open_rows = {e.row_no: e for e in errors if e.severity == 1}
                if retry:
                    if any(
                        e.error_code != "ROW_WRITE_FAILED"
                        or e.error_stage != "WRITE"
                        or e.resolved_task_id
                        or e.resolved_at
                        for e in open_rows.values()
                    ):
                        raise repo.Conflict
                    if not attempt:
                        if records or open_rows.keys() != source.keys():
                            raise repo.Conflict
                        original_issues = {n: open_rows[n].id for n in source}
                    elif any(
                        n is None or original_issues.get(n) != issue.id
                        for n, issue in open_rows.items()
                    ):
                        raise repo.Conflict
                warnings = {
                    (e.row_no, e.column_no, e.error_code) for e in errors if e.severity == 2
                }
                if (
                    not records.keys() <= source.keys()
                    or not open_rows.keys() <= source.keys()
                    or records.keys() & open_rows.keys()
                    or any(e.row_no not in source or e.file_id != file.id for e in errors)
                ):
                    raise repo.Conflict
                for n, record in records.items():
                    row = source[n]
                    if (
                        record.file_id != file.id
                        or record.batch_id != file.batch_id
                        or record.raw_data != row.values
                        or record.cell_meta != (row.meta or None)
                    ):
                        raise repo.Conflict
                if attempt:
                    if (
                        counters(task, sheet, file) == expected
                        and records.keys() == source.keys() - failed
                        and open_rows.keys() == failed
                    ):
                        if retry and (
                            any(r.task_id != task.id for r in records.values())
                            or not await repo.resolutions_match(
                                db, task.id, sid, {n: original_issues[n] for n in records}
                            )
                        ):
                            raise repo.Conflict
                        if any(
                            (n, col, code) not in warnings
                            for n in records
                            for col, code, _ in warnings_for(source[n], tab)
                        ):
                            raise repo.Conflict
                        return
                    if (
                        counters(task, sheet, file) != before
                        or set(records) != previous_rows
                        or {e.id for e in errors} != previous_errors
                    ):
                        raise repo.Conflict
                before = counters(task, sheet, file)
                previous_rows = set(records)
                previous_errors = {e.id for e in errors}
                inserts: list[dict[str, object]] = [
                    dict(
                        file_id=file.id,
                        batch_id=file.batch_id,
                        task_id=task.id,
                        sheet_id=sid,
                        row_no=r.number,
                        raw_data=r.values,
                        cell_meta=r.meta or None,
                    )
                    for r in rows
                    if r.number not in records
                ]
                failed = await repo.write(db, inserts) if inserts else set()
                for row in rows:
                    issue = open_rows.get(row.number)
                    if row.number in failed:
                        if issue is None:
                            report(
                                db,
                                task,
                                "WRITE",
                                "ROW_WRITE_FAILED",
                                "该行无法写入",
                                sheet,
                                row.number,
                            )
                        continue
                    if issue:
                        await resolve(db, task, issue)
                    for col, code, message in warnings_for(row, tab):
                        if (row.number, col, code) not in warnings:
                            report(db, task, "PARSE", code, message, sheet, row.number, col, True)
                good = len(rows) - len(failed)
                sheet.success_rows += good - len(records)
                sheet.failed_rows += len(failed) - len(open_rows)
                sheet.total_rows = sheet.success_rows + sheet.failed_rows
                if not tab.dictionary:
                    task.success_rows += good
                    task.failed_rows += len(failed)
                    if retry:
                        task.current_sheet_name = sheet.sheet_name
                        sheet.status = state(sheet.success_rows, sheet.failed_rows > 0)
                    add_business(batch, file, good - len(records), len(failed) - len(open_rows))
                expected = counters(task, sheet, file)
                await repo.check_deadline(db, task)
                committing = True
            return
        except (SQLAlchemyError, OSError):
            if not committing or attempt:
                raise


async def prepare(
    sessions: Sessions, job: repo.Execution, book: Workbook, valid: bool
) -> list[Sheet]:
    async with sessions.begin() as db:
        batch, file, task = await repo.writing(db, job)
        sheets = await repo.all_sheets(db, file.id)
        existing = bool(sheets)
        retry = job.task_type == 1
        if (
            file.sheet_count not in (0, len(book.tabs))
            or (existing and (not job.task_type or len(sheets) != len(book.tabs)))
            or (not existing and file.sheet_count)
            or (retry and (not existing or not valid or not file.scan_complete))
        ):
            raise repo.Conflict
        file.sheet_count = len(book.tabs)
        issues = await repo.issues(db, file.id)
        if retry and (
            rescan_blocked(repo.LockedDetails(sheets, issues))
            or task.total_rows != await retry_count(db, file.id)
        ):
            raise repo.Conflict
        known = {(e.sheet_id, e.error_code) for e in issues}
        if not valid and (None, "INVALID_DICTIONARY") not in known:
            report(db, task, "HEADER", "INVALID_DICTIONARY", "请核对字段字典及所属工作表")
        for n, tab in enumerate(book.tabs, 1):
            size = len(tab.headers)
            attributes = dict(
                sheet_no=n,
                sheet_name=tab.name,
                sheet_type="DICTIONARY" if tab.dictionary else "BUSINESS",
                data_domain=tab.domain,
                header_row=1,
                header_end_row=size,
                data_start_row=size + 1,
                headers=tab.headers,
                header_merges=tab.merges,
            )
            if existing:
                sheet = sheets[n - 1]
                if any(getattr(sheet, k) != v for k, v in attributes.items()):
                    raise repo.Conflict
                if retry:
                    if tab.fault and sheet.scan_complete:
                        raise repo.Conflict
                    continue
                await repo.reconcile(db, sheet)
            else:
                sheet = Sheet(file_id=file.id, **attributes)
                db.add(sheet)
                sheets.append(sheet)
            sheet.status = 4 if tab.fault or not valid else 0
        if retry:
            await repo.check_deadline(db, task)
            return sheets
        if existing:
            business = [s for s in sheets if s.sheet_type == "BUSINESS"]
            add_business(
                batch,
                file,
                sum(s.success_rows for s in business) - file.success_rows,
                sum(s.failed_rows for s in business) - file.failed_rows,
            )
        await db.flush()
        for tab, sheet in zip(book.tabs, sheets, strict=True):
            if tab.fault and valid and (sheet.id, "INVALID_LAYOUT") not in known:
                report(
                    db,
                    task,
                    "HEADER",
                    "INVALID_LAYOUT",
                    "请核对表头、合并区域和字典映射",
                    sheet,
                    *tab.fault,
                )
        await repo.check_deadline(db, task)
        return sheets


def selected_rows(source: Iterator[Row], targets: list[int]) -> tuple[Row, ...]:
    # Keep one decoder per sheet so a non-target shared formula still defines its followers.
    result: list[Row] = []
    for row in source:
        number = targets[len(result)]
        if row.number > number:
            break
        if row.number == number:
            result.append(row)
            if len(result) == len(targets):
                return tuple(result)
    raise repo.Conflict


async def retry_rows(
    sessions: Sessions,
    job: repo.Execution,
    book: Workbook,
    sheets: list[Sheet],
    batch_rows: int,
    progress: Progress,
) -> None:
    for tab, sheet in zip(book.tabs, sheets, strict=True):
        if tab.dictionary or tab.fault or not sheet.scan_complete:
            continue
        # Refill only between reads. The sheet iterator retains formula context across blocks.
        wanted: set[int] = set()
        source = book.rows(tab, targets=wanted)
        last = 0
        while True:
            async with sessions() as db:
                targets = await repo.target_rows(db, sheet.id, last, batch_rows)
            if not targets:
                break
            if targets[0] <= len(tab.headers):
                raise repo.Conflict
            wanted.clear()
            wanted.update(targets)
            chunk = await asyncio.to_thread(selected_rows, source, targets)
            await store(sessions, job, sheet.id, tab, chunk, last)
            progress.tick()
            last = targets[-1]
    async with sessions.begin() as db:
        task = await repo.owner(db, job)
        if task.success_rows + task.failed_rows != task.total_rows:
            raise repo.Conflict


async def parse(
    sessions: Sessions, job: repo.Execution, book: Workbook, batch_rows: int, progress: Progress
) -> bool:
    valid = await asyncio.to_thread(book.inspect)
    sheets = await prepare(sessions, job, book, valid)
    if not valid:
        return False
    if job.task_type == 1:
        await retry_rows(sessions, job, book, sheets, batch_rows, progress)
        return True
    for tab, item in sorted(
        zip(book.tabs, sheets, strict=True), key=lambda pair: not pair[0].dictionary
    ):
        if item.status == 4:
            continue
        async with sessions.begin() as db:
            _, _, task = await repo.writing(db, job)
            sheet = await db.get(Sheet, item.id, with_for_update=True)
            assert sheet
            sheet.status = 1
            task.current_sheet_name = sheet.sheet_name
            await repo.check_deadline(db, task)
        source = (r for r in book.rows(tab) if r.number > len(tab.headers))
        chunks = batched(source, batch_rows)
        last = count = 0
        while chunk := await asyncio.to_thread(next, chunks, ()):
            await store(sessions, job, item.id, tab, chunk, last)
            progress.tick()
            last = chunk[-1].number
            count += len(chunk)
        async with sessions.begin() as db:
            _, _, task = await repo.writing(db, job)
            sheet = await db.get(Sheet, item.id, with_for_update=True)
            assert sheet
            await repo.reconcile(db, sheet)
            if sheet.total_rows != count:
                raise repo.Conflict
            sheet.status = state(sheet.success_rows, sheet.failed_rows > 0)
            sheet.scan_complete = 1
            await repo.check_deadline(db, task)
        if tab.dictionary and sheet.failed_rows:
            return False
    return True


RECOVERABLE = {"ODS_STORAGE_ERROR", "ODS_READ_ERROR", "EXECUTION_EXHAUSTED"}
FAILURES = {
    "ODS_RESOURCE_LIMIT": "文件超出解析资源配置",
    "ODS_ORIGINAL_INVALID": "原件缺失或校验不一致，请核查存储",
    "ODS_CONTENT_CONFLICT": "原件和既有记录不一致，请核查原件及历史记录",
    "ODS_INVALID_WORKBOOK": "无法解析原件，请修正后重新上传",
    "ODS_STORAGE_ERROR": "导入写入中断，请核对服务状态",
    "ODS_READ_ERROR": "读取中断，请核对原件和服务状态",
    "EXECUTION_EXHAUSTED": "导入中断，自动恢复次数已达上限，请查看文件处理建议",
}


def rescan_blocked(details: repo.LockedDetails) -> bool:
    """Check durable file and layout failures while holding the file lock."""
    invalid = set()
    for issue in details.issues:
        if issue.error_code == "INVALID_LAYOUT" and issue.sheet_id is not None:
            invalid.add(issue.sheet_id)
        elif issue.error_code not in RECOVERABLE:
            return True
    if not invalid:
        return False
    return not any(s.sheet_type == "BUSINESS" and s.id not in invalid for s in details.sheets)


async def aggregate(
    db: AsyncSession, file: RawFile, complete: bool, *, locked: repo.LockedDetails | None = None
) -> None:
    sheets = locked.sheets if locked is not None else await repo.all_sheets(db, file.id)
    for sheet in sheets:
        await repo.reconcile(db, sheet)
        if sheet.status < 2:
            sheet.status = state(sheet.success_rows, True)
    business = [s for s in sheets if s.sheet_type == "BUSINESS"]
    file.success_rows = sum(s.success_rows for s in business)
    file.failed_rows = sum(s.failed_rows for s in business)
    file.total_rows = file.success_rows + file.failed_rows
    file.scan_complete = int(complete)
    blocked = not complete or any(s.status in (3, 4) for s in sheets)
    file.status = state(file.success_rows, blocked)


async def terminate(
    db: AsyncSession,
    file: RawFile,
    task: ImportTask,
    complete: bool,
    failure: str | None,
    *,
    locked: repo.LockedDetails | None = None,
) -> None:
    retry = task.task_type == 1
    await aggregate(db, file, bool(file.scan_complete) if retry else complete, locked=locked)
    issues = locked.issues if locked is not None else await repo.issues(db, file.id)
    if failure and not any(e.error_code == failure for e in issues):
        report(
            db,
            task,
            "WRITE" if failure == "ODS_STORAGE_ERROR" else "READ",
            failure,
            FAILURES[failure],
        )
    if complete:
        for issue in issues:
            if issue.error_code in RECOVERABLE:
                await resolve(db, task, issue)
    task.status = state(
        task.success_rows,
        (not complete or task.failed_rows > 0) if retry else file.status in (3, 4),
    )
    if not retry and (complete or failure == "ODS_RESOURCE_LIMIT"):
        task.total_rows = task.success_rows + task.failed_rows
    task.scan_complete = int(complete)
    task.current_sheet_name = None
    task.finished_at = await database_now(db)
    task.lease_expires_at = None


def retry_complete(task: ImportTask, unresolved: int) -> bool:
    """Each committed target either closed its original issue or left that row open."""
    return (
        bool(task.total_rows)
        and task.success_rows + task.failed_rows == task.total_rows
        and unresolved == task.failed_rows
    )


async def finish(
    sessions: Sessions, job: repo.Execution, complete: bool, failure: str | None
) -> None:
    try:
        async with sessions.begin() as db:
            batch, files = await repo.locked_batch(db, job.batch_id)
            file = next((f for f in files if f.id == job.file_id), None)
            if not file or file.status != 1:
                return
            task = await repo.owner(db, job)
            deadline = task.lease_expires_at
            details = None
            if task.task_type == 1 and failure in {"ODS_STORAGE_ERROR", "ODS_READ_ERROR"}:
                # A read after the final COMMIT can fail. Reconstruct completion under the
                # same locks as takeover, without inferring it from progress alone.
                details = await repo.lock_details(db, file.id)
                if (
                    file.scan_complete
                    and not rescan_blocked(details)
                    and retry_complete(task, await retry_count(db, file.id))
                ):
                    complete, failure = True, None
            await terminate(db, file, task, complete, failure, locked=details)
            summarize(batch, files)
            await db.flush()
            if not deadline or await database_now(db) >= deadline:
                raise repo.LostOwnership
    except (SQLAlchemyError, OSError):
        async with sessions() as db:
            saved = await db.get(ImportTask, job.task_id, with_for_update=True)
            if not saved or saved.status < 2 or not saved.finished_at:
                raise


def summarize(batch: Batch, files: list[RawFile]) -> None:
    batch.success_rows = sum(f.success_rows for f in files)
    batch.failed_rows = sum(f.failed_rows for f in files)
    batch.total_rows = batch.success_rows + batch.failed_rows
    batch.status = (
        1
        if any(f.status < 2 for f in files)
        else state(batch.success_rows, any(f.status in (3, 4) for f in files))
    )


async def run(task_id: int) -> None:
    settings = ImportSettings()
    engine = create_engine(settings)
    sessions = session_factory(engine)
    duration = timedelta(seconds=settings.ods_lease_seconds)
    try:
        async with sessions.begin() as db:
            claimed = await repo.claim(db, task_id, duration)
            if not claimed:
                return
            file, task = claimed
            job = repo.Execution(file.batch_id, file.id, task_id, task.task_type)
        progress = Progress()
        heartbeat = asyncio.create_task(
            progress.renew(sessions, job, settings.ods_heartbeat_seconds, duration)
        )
        try:
            complete = False
            failure = None
            try:
                with ExitStack() as stack:
                    source = await asyncio.to_thread(
                        stack.enter_context, original(settings.ods_storage_root, file, progress)
                    )
                    archive = stack.enter_context(await asyncio.to_thread(ZipFile, source))
                    book = await asyncio.to_thread(
                        Workbook,
                        archive,
                        settings.ods_max_expanded_bytes,
                        settings.ods_max_shared_strings_bytes,
                        progress.tick,
                    )
                    complete = await parse(sessions, job, book, settings.ods_batch_rows, progress)
            except InvalidOriginal:
                failure = "ODS_ORIGINAL_INVALID"
            except repo.Conflict:
                failure = "ODS_CONTENT_CONFLICT"
            except ResourceLimit:
                failure = "ODS_RESOURCE_LIMIT"
            except SQLAlchemyError:
                failure = "ODS_STORAGE_ERROR"
            except OSError:
                failure = "ODS_READ_ERROR"
            except repo.LostOwnership:
                return
            except Exception:
                failure = "ODS_INVALID_WORKBOOK"
            await finish(sessions, job, complete, failure)
        except repo.LostOwnership:
            return
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
    finally:
        await engine.dispose()
