from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.auth.service import Authentication, unavailable
from app.modules.auth.tokens import Principal
from app.modules.medical_institutions import repository
from app.modules.medical_institutions.permissions import CHANGE_STATUS, CREATE, UPDATE
from app.modules.medical_institutions.schema import (
    InstitutionCode,
    InstitutionCreate,
    InstitutionDetail,
    InstitutionPage,
    InstitutionQuery,
    InstitutionRow,
    InstitutionStatus,
    InstitutionSummary,
    InstitutionUpdate,
)
from app.modules.operation_logs.events import (
    INSTITUTION_CREATE,
    INSTITUTION_DISABLE,
    INSTITUTION_ENABLE,
    INSTITUTION_UPDATE,
)
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac.service import lock_authorized


def _unavailable() -> ApplicationError:
    return ApplicationError(503, "INSTITUTION_UNAVAILABLE", "医疗机构服务暂不可用")


def _missing() -> ApplicationError:
    return ApplicationError(404, "INSTITUTION_NOT_FOUND", "医疗机构不存在")


class _CodeConflict(Exception):
    """The attempted insert was rolled back and can be retried in a new transaction."""


async def _next_code(session: AsyncSession) -> str:
    # With fixed-width codes the successor of the maximum is free in this snapshot.
    last = await repository.latest_code(session)
    number = 1 if last is None else int(last[2:]) + 1
    if number > 999999:
        raise ApplicationError(409, "INSTITUTION_CODE_EXHAUSTED", "机构编码已用尽")
    return f"MI{number:06d}"


@dataclass
class InstitutionDirectory:
    sessions: async_sessionmaker[AsyncSession]
    user: Principal

    @asynccontextmanager
    async def _transaction(self, log: Recorder | None = None) -> AsyncIterator[AsyncSession]:
        try:
            transaction = log.transaction(self.sessions) if log else self.sessions.begin()
            async with transaction as session:
                yield session
        except IntegrityError as exc:
            field = repository.conflict(exc)
            if field == "name":
                raise ApplicationError(
                    409, "INSTITUTION_NAME_CONFLICT", "医疗机构名称已存在"
                ) from None
            if field == "code":
                raise _CodeConflict from None
            raise
        except (SQLAlchemyError, TimeoutError, OSError):
            raise _unavailable() from None

    @asynccontextmanager
    async def _write(self, code: str, log: Recorder) -> AsyncIterator[tuple[AsyncSession, str]]:
        async with self._transaction(log) as session:
            operator, _ = await lock_authorized(session, self.user, code)
            log.actor = (self.user.user_id, operator)
            yield session, operator

    def _record(self, log: Recorder, action: str, operator: str, result: InstitutionDetail) -> None:
        # Publish only after the transaction has committed. Never queue a profile or patch.
        log.success(
            action,
            self.user.user_id,
            operator,
            institution=(result.id, result.institution_code, result.institution_name),
        )

    async def preview(self) -> InstitutionCode:
        async with self._transaction() as session:
            return InstitutionCode(institution_code=await _next_code(session))

    async def create(self, data: InstitutionCreate, log: Recorder) -> InstitutionDetail:
        log.attempts = (INSTITUTION_CREATE,)
        for _ in range(3):
            try:
                async with self._write(CREATE, log) as (session, operator):
                    code = await _next_code(session)
                    row = await repository.insert(session, code, data)
                    result = InstitutionDetail.model_validate(row)
            except _CodeConflict:
                continue
            self._record(log, INSTITUTION_CREATE, operator, result)
            return result
        raise _unavailable()

    async def list_page(self, query: InstitutionQuery) -> InstitutionPage:
        async with self._transaction() as session:
            # Both SELECTs must see the same data even when the server defaults to READ COMMITTED.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            total, rows = await repository.page(session, query)
        return InstitutionPage(
            items=[InstitutionRow.model_validate(row) for row in rows],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    async def summary(self) -> InstitutionSummary:
        async with self._transaction() as session:
            return InstitutionSummary.model_validate(await repository.summary(session))

    async def detail(self, institution_id: int) -> InstitutionDetail:
        async with self._transaction() as session:
            row = await repository.get(session, institution_id)
            if row is None:
                raise _missing()
            return InstitutionDetail.model_validate(row)

    async def change(
        self, institution_id: int, data: InstitutionUpdate | InstitutionStatus, log: Recorder
    ) -> InstitutionDetail:
        if isinstance(data, InstitutionStatus):
            code = CHANGE_STATUS
            action = INSTITUTION_ENABLE if data.status == 1 else INSTITUTION_DISABLE
        else:
            code, action = UPDATE, INSTITUTION_UPDATE
        log.attempts = (action,)
        async with self._write(code, log) as (session, operator):
            row = await repository.get(session, institution_id, lock=True)
            if row is None:
                raise _missing()
            if isinstance(data, InstitutionUpdate) and row.status == 0:
                raise ApplicationError(409, "INSTITUTION_DISABLED", "医疗机构已停用，请先启用")
            changes = data.model_dump(exclude_unset=True)
            if all(getattr(row, key) == value for key, value in changes.items()):
                return InstitutionDetail.model_validate(row)
            await repository.save(session, row, changes)
            result = InstitutionDetail.model_validate(row)
        self._record(log, action, operator, result)
        return result


def directory(auth: Authentication, user: Principal) -> InstitutionDirectory:
    if auth.sessions is None:
        raise unavailable()
    return InstitutionDirectory(auth.sessions, user)
