import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.auth.tokens import Principal
from app.modules.literature import permissions as perm
from app.modules.literature import source_repository as repository
from app.modules.literature.destination import parse, safe_host
from app.modules.literature.gateway import LiteratureGateway, timed_out
from app.modules.literature.model import LiteratureSource
from app.modules.literature.source_schema import (
    ConnectionResult,
    SourceConfig,
    SourceDetail,
    SourceEdit,
    Sources,
    SourceStatus,
)
from app.modules.literature.source_state import LIFETIME, SourceState
from app.modules.operation_logs import events
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac.service import MyPermissions, lock_authorized


def _conflict() -> ApplicationError:
    return ApplicationError(409, "VERSION_CONFLICT", "数据已更新，请刷新后重试")


def _detail(row: LiteratureSource) -> SourceDetail:
    return SourceDetail(
        id=str(row.id),
        source_type="europe_pmc",
        enabled=bool(row.enabled),
        version=row.version,
        updated_by=str(row.updated_by) if row.updated_by is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
        config=SourceConfig.model_validate(row.config),
        last_test=None,
        test_state="untested",
    )


@dataclass
class SourceDirectory:
    sessions: async_sessionmaker[AsyncSession]
    user: Principal
    gateway: LiteratureGateway
    redis: Redis | None

    def _state(self, detail: SourceDetail) -> SourceState:
        return SourceState(self.redis, int(detail.id), detail.version, detail.config.api_base_url)

    @asynccontextmanager
    async def _session(self, log: Recorder | None = None) -> AsyncIterator[AsyncSession]:
        try:
            async with log.transaction(self.sessions) if log else self.sessions.begin() as session:
                yield session
        except (SQLAlchemyError, OSError, TimeoutError, ValidationError):
            raise ApplicationError(503, "SOURCE_UNAVAILABLE", "数据源服务暂不可用") from None

    async def list_sources(self) -> Sources:
        async with self._session() as session:
            items = [
                _detail(row)
                for row in await repository.all_sources(session)
                if row.source_type == "europe_pmc"
            ]
        for detail in items:
            await self._state(detail).annotate(detail)
        return Sources(items=items)

    async def _current(
        self, session: AsyncSession, source_id: int, version: int, *, lock: bool = True
    ) -> LiteratureSource:
        row = await repository.get(session, source_id, lock=lock)
        if row is None or row.source_type != "europe_pmc":
            raise ApplicationError(404, "SOURCE_NOT_FOUND", "数据源不存在")
        if row.version != version:
            raise _conflict()
        return row

    def _audit(
        self, log: Recorder, action: str, operator: str, before: SourceDetail, after: SourceDetail
    ) -> None:
        log.result(
            action,
            self.user.user_id,
            operator,
            True,
            {
                "id": before.id,
                "before_version": before.version,
                "after_version": after.version,
                "before_host": safe_host(before.config.api_base_url),
                "after_host": safe_host(after.config.api_base_url),
                "before_website": safe_host(before.config.website),
                "after_website": safe_host(after.config.website),
                "before_enabled": before.enabled,
                "after_enabled": after.enabled,
                "api_changed": before.config.api_base_url != after.config.api_base_url,
                "website_changed": before.config.website != after.config.website,
                "name_changed": before.config.name != after.config.name,
                "remark_changed": before.config.remark != after.config.remark,
                "before_timeout": before.config.timeout_seconds,
                "after_timeout": after.config.timeout_seconds,
            },
        )

    async def edit(
        self, source_id: int, data: SourceEdit, access: MyPermissions, log: Recorder
    ) -> SourceDetail:
        log.attempts = (events.SOURCE_UPDATE,)
        async with self._session() as session:
            before = _detail(await self._current(session, source_id, data.version, lock=False))
        changes = data.config.model_dump(exclude_unset=True)
        config = SourceConfig.model_validate(before.config.model_dump() | changes)
        api = parse(config.api_base_url)
        website = parse(config.website)
        config.api_base_url = api.base
        config.website = website.base
        changed = before.config.api_base_url != api.base
        if changed:
            access.require(perm.CHANGE_STATUS)
        # Validate only the proposed destinations. A retired target may no longer resolve.
        try:
            async with asyncio.timeout(config.timeout_seconds):
                await self.gateway.validate(api, config.timeout_seconds)
                await self.gateway.validate(website, config.timeout_seconds)
        except TimeoutError:
            raise timed_out() from None
        async with self._session(log) as session:
            operator, current = await lock_authorized(session, self.user, perm.EDIT)
            if changed:
                current.require(perm.CHANGE_STATUS)
            row = await self._current(session, source_id, data.version)
            if row.config != before.config.model_dump():
                raise _conflict()
            if config == before.config:
                await self._state(before).annotate(before)
                return before
            row.config = config.model_dump()
            if changed:
                row.enabled = 0
            await repository.save(session, row, self.user.user_id)
            saved = _detail(row)
        self._audit(log, events.SOURCE_UPDATE, operator, before, saved)
        return saved

    async def status(self, source_id: int, data: SourceStatus, log: Recorder) -> SourceDetail:
        action = events.SOURCE_ENABLE if data.enabled else events.SOURCE_DISABLE
        log.attempts = (action,)
        if data.enabled:
            # Do not hold a database lock during the peer readiness check.
            async with self._session() as session:
                snapshot = _detail(
                    await self._current(session, source_id, data.version, lock=False)
                )
            if not snapshot.enabled:
                await self.gateway.ready()
        async with self._session(log) as session:
            operator, _ = await lock_authorized(session, self.user, perm.CHANGE_STATUS)
            row = await self._current(session, source_id, data.version)
            before = _detail(row)
            if before.enabled == data.enabled:
                await self._state(before).annotate(before)
                return before
            if data.enabled:
                parse(before.config.api_base_url)
                await self._state(before).annotate(before)
                if before.test_state != "success":
                    raise ApplicationError(409, "TEST_REQUIRED", "请先对当前版本重新测试连接")
            row.enabled = int(data.enabled)
            await repository.save(session, row, self.user.user_id)
            saved = _detail(row)
        self._audit(log, action, operator, before, saved)
        return saved

    async def test(self, source_id: int, version: int, log: Recorder) -> ConnectionResult:
        log.attempts = (events.SOURCE_TEST,)
        # Serialize admission and enablement, but never hold a SQL lock across external I/O.
        async with self._session() as session:
            await lock_authorized(session, self.user, perm.TEST)
            snapshot = _detail(await self._current(session, source_id, version))
            state = self._state(snapshot)
            token = await state.start()
        start = monotonic()
        failure = None
        try:
            await self.gateway.check(
                parse(snapshot.config.api_base_url), snapshot.config.timeout_seconds
            )
        except ApplicationError as exc:
            failure = exc
            if exc.status == 429 and exc.headers:
                await state.backoff(int(exc.headers["Retry-After"]))
        now = datetime.now(UTC)
        outcome = ConnectionResult(
            success=failure is None,
            elapsed_ms=int((monotonic() - start) * 1000),
            tested_at=now,
            expires_at=now + timedelta(seconds=LIFETIME) if failure is None else None,
        )
        async with self._session() as session:
            operator, _ = await lock_authorized(session, self.user, perm.TEST)
            current = await self._current(session, source_id, version)
            if current.config != snapshot.config.model_dump():
                raise _conflict()
            if not await state.finish(token, outcome):
                raise ApplicationError(409, "TEST_SUPERSEDED", "已有更新的连接测试，请刷新")
        if failure is not None:
            raise failure
        self._audit(log, events.SOURCE_TEST, operator, snapshot, snapshot)
        return outcome
