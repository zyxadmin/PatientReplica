"""Atomic admission and bounded reads. File parsing and queue dispatch are separate steps."""

import hashlib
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
from app.modules.admin_users.repository import lock_creator
from app.modules.auth.service import unauthorized
from app.modules.auth.tokens import Principal
from app.modules.medical_institutions import repository as institutions
from app.modules.ods import dispatch, layout, storage
from app.modules.ods import repository as repo
from app.modules.ods import schema as s
from app.modules.operation_logs.events import ODS_CREATE_BATCH
from app.modules.operation_logs.recorder import Recorder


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
            processed_rows=processed,
            progress_percent=min(100, 100 * processed / target) if target else None,
        )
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


class NoAcceptance(Exception):
    def __init__(self, items: list[s.DuplicateFile | s.RejectedFile]):
        self.items = items


def _replay(fingerprint: str, stored_hash: str, receipt: dict[str, object]) -> s.UploadReceipt:
    if fingerprint != stored_hash:
        raise ApplicationError(409, "ODS_IDEMPOTENCY_CONFLICT", "相同幂等键的请求内容不同")
    return s.UploadReceipt.model_validate(receipt)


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

    async def files(self, id_: str, q: s.PageQuery) -> s.OdsPage[s.FileRow]:
        async with self.read(snapshot=True) as db:
            return _page(s.FileRow, _require(await repo.files(db, int(id_), q)), q)

    async def file(self, id_: str) -> s.FileDetail:
        async with self.read() as db:
            return _view(s.FileDetail, _require(await repo.file(db, int(id_))))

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
            return _page(s.ImportIssue, await repo.issues(db, q), q)

    async def issue(self, id_: str) -> s.IssueDetail:
        async with self.read() as db:
            return _view(s.IssueDetail, _require(await repo.issue(db, int(id_))))

    async def records(
        self, id_: str, limit: int, cursor: str | None, start: int | None, nos: list[int] | None
    ) -> s.RecordPage:
        async with self.read(snapshot=True) as db:
            sheet = _require(await repo.sheet(db, int(id_)))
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

            if cursor:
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
            rows = await repo.rows(db, sheet.id, start or 1, limit + 1)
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
                next_cursor=token(rows[-1].row_no, version) if len(rows) > limit else None,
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

    async def admit(
        self, submission: storage.Submission, key: str, log: Recorder
    ) -> s.UploadReceipt:
        actor = self.user.user_id
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        fingerprint = submission.fingerprint()
        links: dict[Path, str] = {}
        deliveries: list[tuple[str, str]] = []
        committing = False
        try:
            async with self.sessions.begin() as db:
                # Order is always administrator then institution. Read the replay and
                # active hashes only after the corresponding writer is serialized.
                name = await lock_creator(db, actor, self.user.version)
                if name is None:
                    raise unauthorized()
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
                if await lock_creator(check, actor, self.user.version) is None:
                    raise _unavailable() from None
                saved = await repo.previous(check, actor, key_hash)
                if saved is None or saved.id != int(receipt.batch_id):
                    committing = False
                    raise _unavailable() from None
                receipt = _replay(fingerprint, saved.request_hash, saved.receipt)
                await self._verify_replay(check, submission, receipt)
        finally:
            if links and not committing:
                await run_in_threadpool(storage.rollback, self.root, links)
        assert name is not None
        log.success(ODS_CREATE_BATCH, actor, name)
        if self.dispatch_enabled:
            await run_in_threadpool(dispatch.send, deliveries)
        return receipt

    async def _insert(
        self,
        db: AsyncSession,
        submission: storage.Submission,
        key: str,
        fingerprint: str,
        links: dict[Path, str],
        deliveries: list[tuple[str, str]],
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
                row, task = await repo.add_file(db, batch, part)
                deliveries.append((str(task.id), task.celery_task_id))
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
