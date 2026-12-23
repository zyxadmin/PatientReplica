"""Atomic admission and bounded reads. File parsing and queue dispatch are separate steps."""

import hashlib
import hmac
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.admin_users.repository import lock_accounts
from app.modules.auth.tokens import Principal
from app.modules.medical_institutions import repository as institutions
from app.modules.ods import (
    dispatch_service,
    execution,
    import_repository,
    import_service,
    layout,
    storage,
)
from app.modules.ods import repository as repo
from app.modules.ods import schema as s
from app.modules.ods.model import ImportTask, RawFile, Sheet
from app.modules.ods.permissions import REPROCESS, UPLOAD, VIEW_RECORDS, VOID
from app.modules.operation_logs.events import (
    ODS_CREATE_BATCH,
    ODS_RESCAN_FILE,
    ODS_RETRY_FAILED_ROWS,
    ODS_VOID_BATCH,
    ODS_VOID_FILE,
)
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac.service import MyPermissions, lock_authorized


def _unavailable() -> ApplicationError:
    return ApplicationError(503, "ODS_UNAVAILABLE", "原始数据服务暂不可用")


def _require[T](value: T | None) -> T:
    if value is None:
        raise ApplicationError(404, "ODS_NOT_FOUND", "未找到记录")
    return value


def _view[T: BaseModel](model: type[T], row: RowMapping) -> T:
    # Only project the query's public fields. MySQL timestamps are stored in UTC.
    values: dict[str, object] = {}
    for key, value in row.items():
        name = str(key)
        if value is not None and (name == "id" or name.endswith("_id") or name.endswith("_by")):
            value = str(value)
        elif isinstance(value, datetime):
            value = value.replace(tzinfo=UTC)
        values[name] = value
    if model is s.ImportTask:
        processed = int(row["success_rows"]) + int(row["failed_rows"])
        target = row["total_rows"]
        values.update(
            dispatch_error_code=dispatch_service.terminal_reason(
                row["status"],
                row["started_at"],
                row["finished_at"],
                row["created_at"],
                row["dispatch_attempts"],
                row["triggered_by"],
                row["task_type"],
            ),
            processed_rows=processed,
            progress_percent=min(100, 100 * processed / target) if target else None,
        )
    # Older stored messages prescribed a rescan even for failed-row retries.
    if (
        model in (s.ImportIssue, s.IssueDetail)
        and values["error_code"] == "EXECUTION_EXHAUSTED"
        and values["error_message"] == "执行中断，已达自动接续上限，请核对后重新扫描"
    ):
        values["error_message"] = import_service.FAILURES["EXECUTION_EXHAUSTED"]
    if model is s.IssueDetail:
        col, number = row["column_no"], row["row_no"]
        values["cell_address"] = f"{layout.letters(col)}{number}" if col and number else None
    return model.model_validate(values)


def _page[T: BaseModel](
    model: type[T], data: tuple[int, list[RowMapping]], query: s.PageQuery
) -> s.OdsPage[T]:
    total, rows = data
    return s.OdsPage(
        items=[_view(model, row) for row in rows],
        total=total,
        page=query.page,
        page_size=query.page_size,
    )


async def institution_options(
    sessions: async_sessionmaker[AsyncSession], q: s.InstitutionOptionQuery
) -> s.OdsPage[s.OdsInstitutionOption]:
    try:
        async with sessions() as db:
            await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            return _page(s.OdsInstitutionOption, await repo.institution_options(db, q), q)
    except (SQLAlchemyError, TimeoutError, OSError):
        raise _unavailable() from None


def overview(item: BaseModel) -> None:
    """Remove free text from response models only. Never modify persistent objects."""
    if isinstance(item, s.OdsPage):
        for row in item.items:
            overview(row)
    elif isinstance(item, s.BatchRow):
        item.batch_name = None
        if isinstance(item, s.BatchDetail):
            item.remark = None
    elif isinstance(item, s.FileRow):
        item.file_name = f"文件 {item.id}.{item.file_type.lower()}"
        if isinstance(item, s.FileDetail):
            item.void_reason = None
            item.patient_trace = None
    elif isinstance(item, s.SheetRow):
        item.sheet_name = f"工作表 {item.sheet_no}"
        item.data_domain = None
    elif isinstance(item, s.ImportTask):
        item.current_sheet_name = None
    elif isinstance(item, s.ImportIssue):
        item.sheet_name = None
        item.error_message = import_service.FAILURES.get(
            item.error_code, "请根据错误码核查导入情况"
        )


class NoAcceptance(Exception):
    def __init__(self, items: list[s.DuplicateFile | s.RejectedFile]):
        self.items = items


def _replay(fingerprint: str, stored_hash: str, receipt: dict[str, object]) -> s.UploadReceipt:
    if fingerprint != stored_hash:
        raise ApplicationError(409, "ODS_IDEMPOTENCY_CONFLICT", "相同幂等键的请求内容不同")
    return s.UploadReceipt.model_validate(receipt)


def blocked(file: RawFile, parent: ImportTask | None, codes: set[str]) -> s.BlockReason | None:
    if file.voided_at:
        return "VOIDED"
    if file.status < 2 or (parent and parent.status < 2):
        return "ACTIVE_TASK"
    if not parent or not parent.finished_at or file.status not in (3, 4):
        return "NO_ACTION"
    if file.file_type != "XLSX" or "ODS_ORIGINAL_INVALID" in codes:
        return "ORIGINAL_INVALID"
    if "ODS_CONTENT_CONFLICT" in codes:
        return "CONTENT_CONFLICT"
    if "ODS_RESOURCE_LIMIT" in codes:
        return "RESOURCE_LIMIT"
    if codes - import_service.RECOVERABLE - {"INVALID_LAYOUT"}:
        return "STRUCTURE_ERROR"
    return None


async def original_valid(root: Path, file: RawFile) -> bool:
    try:
        await run_in_threadpool(execution.verify, root, file)
        return True
    except (execution.InvalidOriginal, OSError):
        return False


async def recommendation(
    db: AsyncSession,
    file: RawFile,
    parent: ImportTask,
    *,
    lock: bool,
) -> tuple[s.ReimportAction | None, s.BlockReason | None, int | None]:
    details = (
        await import_repository.lock_details(db, file.id)
        if lock
        else await import_repository.read_details(db, file.id)
    )
    codes = {e.error_code for e in details.issues}
    reason = blocked(file, parent, codes)
    if reason:
        return None, reason, None
    if import_service.rescan_blocked(details):
        return None, "STRUCTURE_ERROR", None
    if file.scan_complete:
        count = await repo.retry_count(db, file.id)
        if count:
            return "RETRY_FAILED_ROWS", None, count
    elif (
        parent.task_type in (0, 2)
        and parent.status in (3, 4)
        and (
            codes & import_service.RECOVERABLE
            or await import_repository.dictionary_write_failed(db, file.id, details, lock=lock)
            or dispatch_service.terminal_reason(
                parent.status,
                parent.started_at,
                parent.finished_at,
                parent.created_at,
                parent.dispatch_attempts,
                parent.triggered_by,
                parent.task_type,
            )
        )
    ):
        return "RESCAN", None, None
    return None, "STRUCTURE_ERROR" if "INVALID_LAYOUT" in codes else "NO_ACTION", None


def _patient_column(sheet: Sheet, *, invalid_layout: bool = False) -> tuple[int | None, str | None]:
    # Same physical second row and exact label as Workbook.inspect. Index is zero-based.
    headers = sheet.headers
    if not headers or len(headers) != 2 or not all(isinstance(row, list) for row in headers):
        return None, "无法识别业务表头"
    fields = headers[1]
    label = "脱敏患者编号"
    if label not in fields:
        return None, "缺少脱敏患者编号列"
    if fields.count(label) != 1:
        return None, "脱敏患者编号列重复"
    if len(headers[0]) != len(fields) or not all(fields) or invalid_layout:
        return None, "工作表结构异常，请查看导入异常"
    if sheet.status == 4 and not sheet.scan_complete:
        return None, "工作表扫描未完成，请查看导入异常"
    return fields.index(label), None


@dataclass(frozen=True, repr=False)
class PatientQuery:
    number: str
    key: bytes

    @staticmethod
    def version(file: RawFile, sheet: Sheet) -> str:
        # A retry can replace a failure with a success without changing total_rows.
        state = (
            file.updated_at,
            file.success_rows,
            file.voided_at,
            sheet.updated_at,
            sheet.success_rows,
            sheet.failed_rows,
        )
        return hashlib.sha256(str(state).encode()).hexdigest()

    def token(
        self, sheet: Sheet, version: str, row: int = 0, columns: list[int] | None = None
    ) -> str:
        # Row zero is the summary's initial cursor. Only subsequent pages pin a projection.
        body = f"pt1.{row}.{version}"
        payload = f"{body}:{sheet.file_id}:{sheet.id}:{columns if row else None}:{self.number}"
        signature = hmac.digest(self.key, payload.encode(), "sha256").hex()
        return f"{body}.{signature}"

    def resume(self, sheet: Sheet, version: str, cursor: str, columns: list[int]) -> int:
        match = re.fullmatch(r"pt1\.([0-9]{1,10})\.([0-9a-f]{64})\.[0-9a-f]{64}", cursor)
        invalid = ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查患者查询条件和游标")
        if not match:
            raise invalid
        row, old = int(match[1]), match[2]
        if not hmac.compare_digest(cursor, self.token(sheet, old, row, columns)):
            raise invalid
        if old != version:
            raise ApplicationError(409, "ODS_CURSOR_EXPIRED", "文件已更新，请重新查询患者记录")
        return row or 1

    async def statistics(self, db: AsyncSession, file: RawFile) -> s.PatientTrace:
        sheets = await repo.business_sheets(db, file.id)
        # Dictionary write failures can also leave valid business sheets unscanned.
        invalid_layouts = set()
        if any(sheet.status == 4 and not sheet.scan_complete for sheet in sheets):
            invalid_layouts = {
                issue.sheet_id
                for issue in await import_repository.issues(db, file.id, lock=False)
                if issue.error_code == "INVALID_LAYOUT"
            }
        columns = {
            sheet.id: _patient_column(sheet, invalid_layout=sheet.id in invalid_layouts)
            for sheet in sheets
        }
        positions = {sid: pos for sid, (pos, _) in columns.items() if pos is not None}
        counts = await repo.patient_counts(db, file, positions, self.number)
        items: list[s.PatientSheet] = []
        domains: dict[str, s.PatientDomain] = {}
        warnings: list[str] = []
        total = 0
        if file.status not in (2, 5) or not file.scan_complete:
            warnings.append("文件导入尚未完成或存在失败，仅统计已保存的记录")
        if not sheets:
            warnings.append("当前没有可识别的业务工作表")
        for sheet in sheets:
            pos, reason = columns[sheet.id]
            count = counts.get(sheet.id, 0) if pos is not None else None
            total += count or 0
            complete = pos is not None and sheet.status in (2, 5) and bool(sheet.scan_complete)
            if sheet.data_domain:
                domain = domains.setdefault(
                    sheet.data_domain,
                    s.PatientDomain(data_domain=sheet.data_domain, matched_count=0, complete=True),
                )
                domain.matched_count += count or 0
                domain.complete &= complete
            if not complete:
                warnings.append(f"{sheet.sheet_name}：{reason or '仅统计已保存的记录'}")
            items.append(
                s.PatientSheet(
                    sheet_id=str(sheet.id),
                    sheet_no=sheet.sheet_no,
                    sheet_name=sheet.sheet_name,
                    data_domain=sheet.data_domain,
                    queryable=pos is not None,
                    matched_count=count,
                    reason=reason,
                    first_cursor=self.token(sheet, self.version(file, sheet)) if count else None,
                )
            )
        return s.PatientTrace(
            matched_total=total,
            complete=not warnings,
            warnings=warnings,
            sheets=items,
            domains=list(domains.values()),
        )


@dataclass
class Directory:
    sessions: async_sessionmaker[AsyncSession]
    user: Principal
    root: Path
    dispatch_enabled: bool = False

    @asynccontextmanager
    async def read(self, *, snapshot: bool = False) -> AsyncIterator[AsyncSession]:
        try:
            async with self.sessions() as db:
                if snapshot:
                    # Parent lookup, total and items must agree under READ COMMITTED too.
                    await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                yield db
        except (SQLAlchemyError, TimeoutError, OSError):
            raise _unavailable() from None

    async def summary(self) -> s.OdsSummary:
        async with self.read() as db:
            row = await repo.summary(db)
            return s.OdsSummary.model_validate({**row, "updated_at": datetime.now(UTC)})

    async def batches(self, q: s.BatchQuery) -> s.OdsPage[s.BatchRow]:
        async with self.read(snapshot=True) as db:
            return _page(s.BatchRow, await repo.batches(db, q), q)

    async def batch(self, id_: str) -> s.BatchDetail:
        async with self.read() as db:
            return _view(s.BatchDetail, _require(await repo.batch(db, int(id_))))

    @asynccontextmanager
    async def _void(
        self, target: int, body: s.OdsVoid, log: Recorder, *, whole_batch: bool
    ) -> AsyncIterator[tuple[AsyncSession, MyPermissions]]:
        if not await run_in_threadpool(storage.ready_for_void, self.root):
            raise ApplicationError(503, "ODS_NOT_READY", "原件存储目录不可用，暂时无法作废")
        actor = self.user.user_id
        try:
            async with log.transaction(self.sessions) as db:
                name, access = await lock_authorized(db, self.user, VOID)
                log.actor = (actor, name)
                bid = _require(await repo.void_batch_id(db, target, whole_batch=whole_batch))
                batch, files = await import_repository.locked_batch(db, bid)
                targets = files if whole_batch else [f for f in files if f.id == target]
                if not targets:
                    raise ApplicationError(409, "ODS_ALREADY_VOIDED", "目标已作废，请刷新后查看")
                if any(f.status < 2 for f in targets) or await repo.has_active_task(db, targets):
                    raise ApplicationError(409, "ODS_ACTIVE_TASK", "存在等待或运行中的导入任务")

                now = await repo.database_now(db)
                for file in targets:
                    file.voided_at = now
                    file.voided_by = actor
                    file.void_reason = body.void_reason
                remaining = [f for f in files if f.voided_at is None]
                batch.file_count = len(remaining)
                import_service.summarize(batch, remaining)
                if not remaining:
                    batch.status = 6
                await db.flush()
                # Validate the response before committing, while the same rows are locked.
                yield db, access
        except (SQLAlchemyError, TimeoutError):
            raise _unavailable() from None
        log.success(ODS_VOID_BATCH if whole_batch else ODS_VOID_FILE, actor, name)

    async def void_batch(self, bid: int, body: s.OdsVoid, log: Recorder) -> s.BatchDetail:
        async with self._void(bid, body, log, whole_batch=True) as (db, access):
            detail = _view(s.BatchDetail, _require(await repo.batch(db, bid)))
            if VIEW_RECORDS not in access.permissions:
                overview(detail)
            return detail

    async def void_file(self, fid: int, body: s.OdsVoid, log: Recorder) -> s.FileDetail:
        async with self._void(fid, body, log, whole_batch=False) as (db, access):
            detail = _view(s.FileDetail, _require(await repo.file(db, fid)))
            parent = await import_repository.latest(db, fid, lock=True)
            detail.latest_task_id = str(parent.id) if parent else None
            detail.action_block_reason = "VOIDED"
            if VIEW_RECORDS not in access.permissions:
                overview(detail)
            return detail

    async def files(self, id_: str, q: s.PageQuery) -> s.OdsPage[s.FileRow]:
        async with self.read(snapshot=True) as db:
            return _page(s.FileRow, _require(await repo.files(db, int(id_), q)), q)

    async def file(self, id_: str, patient: PatientQuery | None = None) -> s.FileDetail:
        async with self.read(snapshot=True) as db:
            file = _require(await db.get(RawFile, int(id_)))
            detail = _view(s.FileDetail, _require(await repo.file(db, file.id)))
            if patient:
                detail.patient_trace = await patient.statistics(db, file)
            parent = await import_repository.latest(db, file.id)
            detail.latest_task_id = str(parent.id) if parent else None
            reason = blocked(file, parent, set())
            if reason or not parent:
                detail.action_block_reason = reason
            elif not self.dispatch_enabled:
                detail.action_block_reason = "NOT_READY"
            else:
                detail.recommended_action, detail.action_block_reason, _ = await recommendation(
                    db, file, parent, lock=False
                )
        if detail.recommended_action and not await original_valid(self.root, file):
            detail.recommended_action = None
            detail.action_block_reason = "ORIGINAL_INVALID"
        return detail

    async def tasks(self, id_: str, q: s.PageQuery) -> s.OdsPage[s.ImportTask]:
        async with self.read(snapshot=True) as db:
            return _page(s.ImportTask, _require(await repo.tasks(db, int(id_), q)), q)

    async def task(self, id_: str) -> s.ImportTask:
        async with self.read() as db:
            return _view(s.ImportTask, _require(await repo.task(db, int(id_))))

    async def sheets(self, id_: str, q: s.PageQuery) -> s.OdsPage[s.SheetRow]:
        async with self.read(snapshot=True) as db:
            return _page(s.SheetRow, _require(await repo.sheets(db, int(id_), q)), q)

    async def sheet(self, id_: str) -> s.SheetDetail:
        async with self.read() as db:
            row = _require(await repo.sheet(db, int(id_)))
            return s.SheetDetail.model_validate(
                {**vars(row), "id": str(row.id), "file_id": str(row.file_id)}
            )

    async def dictionary(self, id_: str, q: s.PageQuery) -> s.OdsPage[s.DictionaryEntry]:
        async with self.read(snapshot=True) as db:
            _require(await repo.file(db, int(id_)))
            sheet = await repo.dictionary_sheet(db, int(id_))
            if sheet is None or not sheet.headers:
                return s.OdsPage(items=[], total=0, page=q.page, page_size=q.page_size)
            total, rows = await repo.dictionary(db, sheet.id, q)
            items = [layout.definition(sheet.headers[0], r.row_no, r.raw_data) for r in rows]
            return s.OdsPage(items=items, total=total, page=q.page, page_size=q.page_size)

    async def issues(self, q: s.ImportErrorQuery) -> s.OdsPage[s.ImportIssue]:
        async with self.read(snapshot=True) as db:
            page = _page(s.ImportIssue, await repo.issues(db, q), q)
            files = await self._retry_files(db, page.items)
        await self._check_originals(page.items, files)
        return page

    async def issue(self, id_: str) -> s.IssueDetail:
        async with self.read(snapshot=True) as db:
            item = _view(s.IssueDetail, _require(await repo.issue(db, int(id_))))
            files = await self._retry_files(db, [item])
        await self._check_originals([item], files)
        return item

    async def _retry_files(self, db: AsyncSession, items: list[s.ImportIssue]) -> list[RawFile]:
        ids = {int(item.file_id) for item in items if item.retryable}
        if not self.dispatch_enabled or not ids:
            return []
        return [
            f
            for f, p, codes in await import_repository.retry_files(db, ids)
            if f.scan_complete and not blocked(f, p, codes)
        ]

    async def _check_originals(self, items: list[s.ImportIssue], files: list[RawFile]) -> None:
        valid = {str(f.id) for f in files if await original_valid(self.root, f)}
        for item in items:
            item.retryable = item.retryable and item.file_id in valid

    async def records(
        self,
        id_: str,
        limit: int,
        cursor: str | None,
        start: int | None,
        nos: list[int] | None,
        patient: PatientQuery | None = None,
        file_id: str | None = None,
    ) -> s.RecordPage:
        async with self.read(snapshot=True) as db:
            sheet = _require(await repo.sheet(db, int(id_)))
            if patient and (str(sheet.file_id) != file_id or sheet.sheet_type != "BUSINESS"):
                raise ApplicationError(404, "ODS_NOT_FOUND", "未找到记录")
            headers = sheet.headers or []
            merges = sheet.header_merges or []
            fields = headers[-1] if headers else []
            selected = sorted(nos) if nos else list(range(1, len(fields) + 1))
            invalid = ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查列号和游标")
            if selected and selected[-1] > len(fields):
                raise invalid
            version = hashlib.sha256(
                f"{sheet.updated_at}:{sheet.success_rows}".encode()
            ).hexdigest()

            def token(n: int, v: str) -> str:
                key = hashlib.sha256(f"{id_}:{selected}:{n}:{v}".encode()).hexdigest()
                return f"{n}.{v}.{key}"

            if patient:
                if not cursor or start is not None:
                    raise invalid
                file = _require(await db.get(RawFile, sheet.file_id))
                version = patient.version(file, sheet)
                start = patient.resume(sheet, version, cursor, selected)
                index, _ = _patient_column(sheet)
                if index is None:
                    raise invalid
                rows = await repo.patient_rows(
                    db, file, sheet.id, index, patient.number, start, limit + 1
                )
            elif cursor:
                parts = cursor.split(".", 2)
                if len(parts) != 3 or len(parts[0]) > 10 or not parts[0].isdecimal():
                    raise invalid
                start = int(parts[0])
                if start < 1 or cursor != token(start, parts[1]):
                    raise invalid
                if parts[1] != version:
                    raise ApplicationError(409, "ODS_CURSOR_EXPIRED", "工作表已更新，请重新查询")
            try:
                groups = (
                    layout.categories(headers[0], merges)
                    if len(headers) > 1
                    else [None] * len(fields)
                )
            except ValueError:
                # A rejected sheet may retain invalid merge coordinates for diagnosis.
                groups = headers[0] if len(headers) > 1 else [None] * len(fields)
            links = await repo.links(db, sheet) if sheet.sheet_type == "BUSINESS" else {}
            if not patient:
                rows = await repo.rows(db, sheet.id, start or 1, limit + 1)
            next_cursor = None
            if len(rows) > limit:
                next_row = rows[-1].row_no
                next_cursor = (
                    patient.token(sheet, version, next_row, selected)
                    if patient
                    else token(next_row, version)
                )
            return s.RecordPage(
                sheet_id=id_,
                sheet_name=sheet.sheet_name,
                data_domain=sheet.data_domain,
                headers=headers,
                header_merges=merges,
                columns=[
                    s.OdsColumn(
                        column_no=i,
                        category=groups[i - 1],
                        field_name=fields[i - 1],
                        dictionary_row_no=links.get(i),
                    )
                    for i in selected
                ],
                items=[
                    s.RawRow(
                        id=str(r.id),
                        row_no=r.row_no,
                        raw_data=[
                            r.raw_data[i - 1] if i <= len(r.raw_data) else None for i in selected
                        ],
                    )
                    for r in rows[:limit]
                ],
                next_cursor=next_cursor,
            )

    async def _verify_replay(
        self, db: AsyncSession, upload: storage.Submission, receipt: s.UploadReceipt
    ) -> None:
        # A duplicate can reference a file in an older batch, or another part in this one.
        expected: set[tuple[int, int, str]] = set()
        for item in receipt.files:
            if isinstance(item, s.AcceptedFile):
                file_id, batch_id = item.file_id, receipt.batch_id
            elif isinstance(item, s.DuplicateFile):
                file_id, batch_id = item.existing_file_id, item.existing_batch_id
            else:
                continue
            if item.index >= len(upload.parts):
                raise storage.unavailable()
            expected.add((int(file_id), int(batch_id), upload.parts[item.index].digest))
        ids = {item[0] for item in expected}
        rows = await repo.originals(db, int(upload.fields.institution_id), ids)
        if not rows or {(r.id, r.batch_id, r.file_hash) for r in rows} != expected:
            raise storage.unavailable()
        for row in rows:
            await run_in_threadpool(
                storage.verify, self.root, row.file_path, row.file_size, row.file_hash
            )

    async def reimport(
        self, fid: int, action: s.ReimportAction, expected: str | None, log: Recorder
    ) -> s.ImportTask:
        if not self.dispatch_enabled:
            raise ApplicationError(503, "ODS_NOT_READY", "重新导入服务暂未开放")
        retry = action == "RETRY_FAILED_ROWS"
        conflict = ApplicationError(
            409,
            "ODS_RETRY_UNAVAILABLE" if retry else "ODS_RESCAN_UNAVAILABLE",
            "当前文件无法执行此操作，请刷新并核对任务和原件",
        )
        actor = self.user.user_id
        async with self.read(snapshot=True) as db:
            snapshot = _require(await db.get(RawFile, fid))
            previous = await import_repository.latest(db, fid)
            if (
                not previous
                or blocked(snapshot, previous, set())
                or (expected is not None and expected != str(previous.id))
                or bool(snapshot.scan_complete) != retry
            ):
                raise conflict
        if not await original_valid(self.root, snapshot):
            raise conflict
        accepted: s.ImportTask | None = None
        try:
            async with log.transaction(self.sessions) as db:
                name, access = await lock_authorized(db, self.user, REPROCESS)
                log.actor = (actor, name)
                batch, files = await import_repository.locked_batch(db, snapshot.batch_id)
                file = next((f for f in files if f.id == fid), None)
                parent = await import_repository.latest(db, fid, lock=True)
                if (
                    not file
                    or not parent
                    or parent.id != previous.id
                    or (file.file_hash, file.file_size, file.file_path)
                    != (snapshot.file_hash, snapshot.file_size, snapshot.file_path)
                ):
                    raise conflict
                allowed, _, targets = await recommendation(db, file, parent, lock=True)
                if allowed != action:
                    raise conflict
                tid = await import_repository.enqueue_successor(
                    db, file, parent, actor, targets=targets
                )
                import_service.summarize(batch, files)
                accepted = _view(s.ImportTask, _require(await repo.task(db, tid)))
                if VIEW_RECORDS not in access.permissions:
                    overview(accepted)
        except (SQLAlchemyError, TimeoutError, OSError):
            if accepted is None:
                raise _unavailable() from None
            async with self.read() as check:
                saved = await check.get(ImportTask, int(accepted.id), with_for_update=True)
                if saved is None:
                    log.outcome = "pending"
                    raise _unavailable() from None
                if (
                    saved.triggered_by != actor
                    or saved.file_id != fid
                    or saved.parent_task_id != previous.id
                    or saved.task_type != accepted.task_type
                ):
                    raise _unavailable() from None
                log.outcome = "committed"
        log.success(ODS_RETRY_FAILED_ROWS if retry else ODS_RESCAN_FILE, actor, name)
        await dispatch_service.deliver(self.sessions, tid, initial=True)
        return accepted

    async def admit(
        self, submission: storage.Submission, key: str, log: Recorder
    ) -> s.UploadReceipt:
        log.attempts = (ODS_CREATE_BATCH,)
        actor = self.user.user_id
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        fingerprint = submission.fingerprint()
        links: dict[Path, str] = {}
        deliveries: list[int] = []
        committing = False
        try:
            async with log.transaction(self.sessions) as db:
                # Order is always actor and grants, then institution. Read the replay and
                # active hashes only after the corresponding writer is serialized.
                name, _ = await lock_authorized(db, self.user, UPLOAD)
                log.actor = (actor, name)
                org = await institutions.get(db, int(submission.fields.institution_id), lock=True)
                prior = await repo.previous(db, actor, key_hash)
                if prior is not None:
                    replay = _replay(fingerprint, prior.request_hash, prior.receipt)
                    await self._verify_replay(db, submission, replay)
                    return replay
                if org is None or org.status != 1:
                    raise ApplicationError(
                        409, "ODS_INSTITUTION_UNAVAILABLE", "请选择已启用的医疗机构"
                    )
                receipt = await self._insert(
                    db, submission, key_hash, fingerprint, links, deliveries
                )
                await db.flush()
                await run_in_threadpool(storage.publish, self.root, links)
                committing = True
        except (SQLAlchemyError, TimeoutError, OSError):
            if not committing:
                raise _unavailable() from None
            # COMMIT may have succeeded even if its acknowledgement was lost.
            # Reacquire the writer lock before deciding whether unlinking is safe.
            async with self.read() as check:
                # This is reconciliation of an already authorized attempt, not a new admission.
                if actor not in await lock_accounts(check, {actor}):
                    raise _unavailable() from None
                saved = await repo.previous(check, actor, key_hash)
                if saved is None or saved.id != int(receipt.batch_id):
                    committing = False
                    log.outcome = "pending"
                    raise _unavailable() from None
                receipt = _replay(fingerprint, saved.request_hash, saved.receipt)
                await self._verify_replay(check, submission, receipt)
                log.outcome = "committed"
        finally:
            if links and not committing:
                await run_in_threadpool(storage.rollback, self.root, links)
        log.success(ODS_CREATE_BATCH, actor, name)
        if self.dispatch_enabled:
            for task_id in deliveries:
                await dispatch_service.deliver(self.sessions, task_id, initial=True)
        return receipt

    async def _insert(
        self,
        db: AsyncSession,
        submission: storage.Submission,
        key: str,
        fingerprint: str,
        links: dict[Path, str],
        deliveries: list[int],
    ) -> s.UploadReceipt:
        org = int(submission.fields.institution_id)
        digests = {p.digest for p in submission.parts if not p.rejection}
        known = await repo.existing(db, org, digests)
        for row in known.values():
            await run_in_threadpool(
                storage.verify, self.root, row.file_path, row.file_size, row.file_hash
            )
        count = len(digests - known.keys())
        batch = (
            await repo.create_batch(
                db, submission.fields, self.user.user_id, key, fingerprint, count
            )
            if count
            else None
        )
        items: list[s.AcceptedFile | s.DuplicateFile | s.RejectedFile] = []
        rejected = 0
        for index, part in enumerate(submission.parts):
            if part.rejection:
                items.append(
                    s.RejectedFile(index=index, result="REJECTED", reason_code=part.rejection)
                )
                rejected += 1
            elif part.digest in known:
                existing = known[part.digest]
                items.append(
                    s.DuplicateFile(
                        index=index,
                        result="DUPLICATE",
                        existing_batch_id=str(existing.batch_id),
                        existing_file_id=str(existing.id),
                    )
                )
            else:
                assert batch is not None
                row, task = await repo.add_file(db, batch, part, schedule=self.dispatch_enabled)
                deliveries.append(task.id)
                known[part.digest] = row
                links[part.path] = row.file_path
                items.append(
                    s.AcceptedFile(
                        index=index, result="ACCEPTED", file_id=str(row.id), task_id=str(task.id)
                    )
                )
        if batch is None:
            raise NoAcceptance([i for i in items if not isinstance(i, s.AcceptedFile)])
        result = s.UploadReceipt(
            batch_id=str(batch.id),
            batch_no=batch.batch_no,
            accepted_count=count,
            rejected_count=rejected,
            duplicate_count=len(items) - count - rejected,
            files=items,
        )
        batch.receipt = result.model_dump(mode="json")
        return result
