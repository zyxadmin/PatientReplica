"""Single-file consumer. The worker owns its event loop and never needs API signing keys."""

import hashlib
from itertools import batched
from pathlib import Path
from zipfile import ZipFile

from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DatabaseSettings
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.ods import import_repository as repo
from app.modules.ods.model import ImportErrorRow, ImportTask, RawFile, Sheet
from app.modules.ods.workbook import ResourceLimit, Row, Tab, Workbook


class ImportSettings(DatabaseSettings):
    # The shared engine uses this setting for socket reads as well as connections.
    # Large INSERT/COMMIT responses may exceed the HTTP service's short deadline.
    db_connect_timeout: int = Field(20, ge=1, le=60)
    ods_storage_root: Path
    ods_batch_rows: int = Field(500, ge=1)
    ods_max_expanded_bytes: int = Field(2**31, ge=1)
    ods_max_shared_strings_bytes: int = Field(64 * 1024**2, ge=1)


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


async def store(
    db: AsyncSession, file: RawFile, task: ImportTask, sheet: Sheet, tab: Tab, rows: tuple[Row, ...]
) -> None:
    async with db.begin():
        failed = await repo.write(
            db,
            [
                dict(
                    file_id=file.id,
                    batch_id=file.batch_id,
                    task_id=task.id,
                    sheet_id=sheet.id,
                    row_no=r.number,
                    raw_data=r.values,
                    cell_meta=r.meta or None,
                )
                for r in rows
            ],
        )
        for r in rows:
            if r.number in failed:
                report(db, task, "WRITE", "ROW_WRITE_FAILED", "该行无法写入", sheet, r.number)
                continue
            if tab.patient and not (r.values[tab.patient - 1] or "").strip():
                report(
                    db,
                    task,
                    "PARSE",
                    "MISSING_PATIENT_ID",
                    "缺少脱敏患者编号",
                    sheet,
                    r.number,
                    tab.patient,
                    True,
                )
            for index, meta in r.meta.items():
                if isinstance(meta, dict) and meta.get("reason"):
                    report(
                        db,
                        task,
                        "PARSE",
                        str(meta["reason"]),
                        "已保留原值，请核对单元格格式或公式",
                        sheet,
                        r.number,
                        int(index),
                        True,
                    )
        good = len(rows) - len(failed)
        sheet.success_rows += good
        sheet.failed_rows += len(failed)
        sheet.total_rows += len(rows)
        if not tab.dictionary:
            task.success_rows += good
            task.failed_rows += len(failed)


async def parse(
    db: AsyncSession, file: RawFile, task: ImportTask, book: Workbook, batch_rows: int
) -> bool:
    valid = book.inspect()
    sheets: list[Sheet] = []
    async with db.begin():
        file.sheet_count = len(book.tabs)
        if not valid:
            report(db, task, "HEADER", "INVALID_DICTIONARY", "请核对字段字典及所属工作表")
        for n, tab in enumerate(book.tabs, 1):
            size = len(tab.headers)
            sheet = Sheet(
                file_id=file.id,
                sheet_no=n,
                sheet_name=tab.name,
                sheet_type="DICTIONARY" if tab.dictionary else "BUSINESS",
                data_domain=tab.domain,
                success_rows=0,
                failed_rows=0,
                total_rows=0,
                header_row=1,
                header_end_row=size,
                data_start_row=size + 1,
                headers=tab.headers,
                header_merges=tab.merges,
                status=4 if tab.fault or not valid else 0,
            )
            db.add(sheet)
            sheets.append(sheet)
        await db.flush()
        for tab, sheet in zip(book.tabs, sheets, strict=True):
            if tab.fault and valid:
                report(
                    db,
                    task,
                    "HEADER",
                    "INVALID_LAYOUT",
                    "请核对表头、合并区域和字典映射",
                    sheet,
                    *tab.fault,
                )
    if not valid:
        return False
    for tab, sheet in sorted(
        zip(book.tabs, sheets, strict=True), key=lambda pair: not pair[0].dictionary
    ):
        if sheet.status == 4:
            continue
        async with db.begin():
            sheet.status = 1
            task.current_sheet_name = sheet.sheet_name
        source = (r for r in book.rows(tab) if r.number > len(tab.headers))
        for chunk in batched(source, batch_rows):
            await store(db, file, task, sheet, tab, chunk)
        async with db.begin():
            await repo.reconcile(db, sheet)
            sheet.status = state(sheet.success_rows, sheet.failed_rows > 0)
            sheet.scan_complete = 1
        if tab.dictionary and sheet.failed_rows:
            return False
    return True


async def finish(
    db: AsyncSession, file_id: int, task_id: int, batch_id: int, complete: bool, failure: str | None
) -> None:
    async with db.begin():
        batch, files = await repo.locked_batch(db, batch_id)
        file = next(f for f in files if f.id == file_id)
        task = await db.get(ImportTask, task_id, with_for_update=True)
        assert task is not None
        if failure:
            stage = "WRITE" if failure == "ODS_STORAGE_ERROR" else "READ"
            report(
                db,
                task,
                stage,
                failure,
                "文件超出解析资源配置"
                if failure == "ODS_RESOURCE_LIMIT"
                else "无法完成导入，请核对文件和服务状态",
            )
        sheets = await repo.all_sheets(db, file_id)
        for sheet in sheets:
            if sheet.status < 2:
                await repo.reconcile(db, sheet)
                sheet.status = state(sheet.success_rows, True)
        business = [s for s in sheets if s.sheet_type == "BUSINESS"]
        file.success_rows = task.success_rows = sum(s.success_rows for s in business)
        file.failed_rows = task.failed_rows = sum(s.failed_rows for s in business)
        file.total_rows = task.total_rows = file.success_rows + file.failed_rows
        file.scan_complete = task.scan_complete = int(complete)
        file.status = task.status = state(
            file.success_rows, not complete or any(s.status in (3, 4) for s in sheets)
        )
        task.finished_at = repo.now()
        task.current_sheet_name = None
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
    try:
        async with sessions() as db:
            async with db.begin():
                job = await repo.claim(db, task_id)
                if job is None:
                    return
                file, task = job
                file_id, batch_id = file.id, file.batch_id
            complete = False
            failure = None
            try:
                root = settings.ods_storage_root
                path = root / file.file_path
                if (
                    not root.is_absolute()
                    or path.parent != root
                    or path.is_symlink()
                    or file.file_type != "XLSX"
                ):
                    raise ValueError("Invalid original")
                with path.open("rb") as source:
                    if (
                        path.stat().st_size != file.file_size
                        or hashlib.file_digest(source, "sha256").hexdigest() != file.file_hash
                    ):
                        raise ValueError("Original mismatch")
                    with ZipFile(source) as archive:
                        workbook = Workbook(
                            archive,
                            settings.ods_max_expanded_bytes,
                            settings.ods_max_shared_strings_bytes,
                        )
                        complete = await parse(db, file, task, workbook, settings.ods_batch_rows)
            except ResourceLimit:
                failure = "ODS_RESOURCE_LIMIT"
            except SQLAlchemyError:
                failure = "ODS_STORAGE_ERROR"
            except Exception:
                failure = "ODS_READ_ERROR"
        async with sessions() as db:
            await finish(db, file_id, task_id, batch_id, complete, failure)
    finally:
        await engine.dispose()
