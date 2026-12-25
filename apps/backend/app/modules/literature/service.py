from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.auth.service import Authentication, unavailable
from app.modules.auth.tokens import Principal
from app.modules.literature import repository
from app.modules.literature.permissions import MANAGE
from app.modules.literature.schema import (
    DiseaseCreate,
    DiseaseDetail,
    DiseasePage,
    DiseasePatch,
    DiseaseQuery,
)
from app.modules.operation_logs import events
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac.service import lock_authorized


def _unavailable() -> ApplicationError:
    return ApplicationError(503, "DISEASE_UNAVAILABLE", "病种服务暂不可用")


@dataclass
class DiseaseDirectory:
    sessions: async_sessionmaker[AsyncSession]
    user: Principal

    async def list_page(self, query: DiseaseQuery) -> DiseasePage:
        try:
            async with self.sessions.begin() as session:
                await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                total, rows = await repository.page(session, query)
                return DiseasePage(
                    items=[DiseaseDetail.model_validate(row) for row in rows],
                    total=total,
                    page=query.page,
                    page_size=query.page_size,
                )
        except (SQLAlchemyError, TimeoutError, OSError):
            raise _unavailable() from None

    @asynccontextmanager
    async def _write(self, log: Recorder, action: str) -> AsyncIterator[tuple[AsyncSession, str]]:
        log.attempts = (action,)
        try:
            async with log.transaction(self.sessions) as session:
                operator, _ = await lock_authorized(session, self.user, MANAGE)
                log.actor = (self.user.user_id, operator)
                yield session, operator
        except IntegrityError as exc:
            args = exc.orig.args if exc.orig else ()
            if len(args) >= 2 and args[0] == 1062 and "uq_literature_disease_name" in str(args[1]):
                raise ApplicationError(409, "DISEASE_NAME_CONFLICT", "病种名称已存在") from None
            raise _unavailable() from None
        except (SQLAlchemyError, TimeoutError, OSError):
            raise _unavailable() from None

    def _publish(
        self,
        log: Recorder,
        action: str,
        operator: str,
        before: DiseaseDetail | None,
        after: DiseaseDetail,
    ) -> None:
        # Only change flags and status cross the broker boundary. Never copy the input.
        log.result(
            action,
            self.user.user_id,
            operator,
            True,
            {
                "id": after.id,
                "before_enabled": before.enabled if before else None,
                "after_enabled": after.enabled,
                "keywords_changed": before is None or before.keywords != after.keywords,
                "aliases_changed": before.aliases != after.aliases
                if before
                else bool(after.aliases.zh or after.aliases.en),
                "name_changed": before is None
                or (before.name_zh, before.name_en) != (after.name_zh, after.name_en),
            },
        )

    async def create(self, data: DiseaseCreate, log: Recorder) -> DiseaseDetail:
        async with self._write(log, events.DISEASE_CREATE) as (session, operator):
            row = await repository.insert(session, data, self.user.user_id)
            result = DiseaseDetail.model_validate(row)
        self._publish(log, events.DISEASE_CREATE, operator, None, result)
        return result

    async def update(self, disease_id: int, patch: DiseasePatch, log: Recorder) -> DiseaseDetail:
        action = events.DISEASE_UPDATE
        if patch.model_fields_set == {"version", "enabled"}:
            action = events.DISEASE_ENABLE if patch.enabled else events.DISEASE_DISABLE
        async with self._write(log, action) as (session, operator):
            row = await repository.lock(session, disease_id)
            if row is None:
                raise ApplicationError(404, "DISEASE_NOT_FOUND", "病种不存在")
            if row.version != patch.version:
                raise ApplicationError(409, "VERSION_CONFLICT", "数据已更新，请刷新后重试")
            before = DiseaseDetail.model_validate(row)
            original = before.model_dump(include=set(DiseaseCreate.model_fields))
            changes = patch.model_dump(exclude_unset=True, exclude={"version"})
            if "aliases" in changes:
                changes["aliases"] = original["aliases"] | changes["aliases"]
            merged = DiseaseCreate.model_validate(original | changes)
            if merged.model_dump() == original:
                return before
            await repository.save(session, row, merged, self.user.user_id)
            result = DiseaseDetail.model_validate(row)
        self._publish(log, action, operator, before, result)
        return result


def directory(auth: Authentication, user: Principal) -> DiseaseDirectory:
    if auth.sessions is None:
        raise unavailable()
    return DiseaseDirectory(auth.sessions, user)
