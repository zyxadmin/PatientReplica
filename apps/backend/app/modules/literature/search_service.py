from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.auth.tokens import Principal
from app.modules.literature import repository, source_repository
from app.modules.literature.articles import articles
from app.modules.literature.destination import Destination, parse
from app.modules.literature.gateway import LiteratureGateway, bad_response
from app.modules.literature.pagination import Pagination, invalid_cursor
from app.modules.literature.permissions import SEARCH
from app.modules.literature.search_query import compile_query, invalid
from app.modules.literature.search_schema import (
    Capabilities,
    Conditions,
    PageConditions,
    Phrases,
    PublicDisease,
    PublicSource,
    SearchCount,
    SearchOptions,
    SearchPage,
)
from app.modules.literature.source_schema import SourceConfig
from app.modules.literature.source_state import SourceState
from app.modules.rbac.service import lock_authorized

_DEFAULT = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def changed() -> ApplicationError:
    return ApplicationError(409, "CONFIG_CHANGED", "数据源或病种已变更，请刷新后重查")


@dataclass(frozen=True, repr=False)
class Snapshot:
    endpoint: Destination
    seconds: int
    query: str


@dataclass
class LiteratureSearch:
    sessions: async_sessionmaker[AsyncSession]
    user: Principal
    gateway: LiteratureGateway
    redis: Redis | None

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[AsyncSession]:
        try:
            async with self.sessions.begin() as session:
                yield session
        except (SQLAlchemyError, OSError, TimeoutError, ValidationError):
            raise ApplicationError(503, "SOURCE_UNAVAILABLE", "检索配置暂不可用") from None

    async def options(self) -> SearchOptions:
        sources = []
        async with self._session() as session:
            for row in await source_repository.all_sources(session):
                if not row.enabled or row.source_type != "europe_pmc":
                    continue
                config = SourceConfig.model_validate(row.config)
                address = parse(config.api_base_url)
                sources.append(
                    PublicSource(
                        id=str(row.id),
                        version=row.version,
                        name=config.name,
                        host=address.host,
                        is_default=address.base == _DEFAULT,
                        capabilities=Capabilities(),
                    )
                )
            diseases = [PublicDisease.model_validate(d) for d in await repository.enabled(session)]
        return SearchOptions(sources=sources, diseases=diseases)

    async def _snapshot(
        self,
        session: AsyncSession,
        filters: Conditions,
        phrases: Phrases,
        *,
        cursor: bool = False,
        returning: bool = False,
    ) -> Snapshot:
        await lock_authorized(session, self.user, SEARCH)
        source = await source_repository.get(session, int(filters.source_id), lock=True)
        if (
            source is None
            or source.source_type != "europe_pmc"
            or source.version != filters.source_version
        ):
            raise invalid_cursor() if cursor else changed()
        if not source.enabled:
            if returning:
                raise changed()
            raise ApplicationError(409, "SOURCE_DISABLED", "数据源已停用，请重新选择")
        config = SourceConfig.model_validate(source.config)
        keywords = phrases.temporary_terms
        if filters.disease_id is not None:
            disease = await repository.lock(session, int(filters.disease_id))
            if not disease or not disease.enabled or disease.version != filters.disease_version:
                raise invalid_cursor() if cursor else changed()
            keywords = PublicDisease.model_validate(disease).keywords
        return Snapshot(
            parse(config.api_base_url),
            config.timeout_seconds,
            compile_query(filters, keywords, phrases.extra_terms),
        )

    async def search(self, filters: Conditions, phrases: Phrases, token: str | None) -> SearchCount:
        if bool(filters.disease_id) == bool(phrases.temporary_terms):
            raise invalid()
        codec = Pagination.configured(self.gateway.settings)
        size = filters.page_size if isinstance(filters, PageConditions) else None
        # Serialize admission against administrative changes, never hold locks across DNS/HTTP.
        async with self._session() as session:
            current = await self._snapshot(session, filters, phrases, cursor=token is not None)
            endpoint = current.endpoint
            scope = codec.scope(self.user, filters, current.query, endpoint.base)
            previous = codec.open(token, scope) if token is not None else None
            params = {
                "format": "json",
                "query": current.query,
                "resultType": "core" if size else "idlist",
                "pageSize": str(size or 1),
            }
            if previous is not None:
                params["cursorMark"] = previous
            target = self.gateway.target(endpoint, params)
            state = SourceState(
                self.redis, int(filters.source_id), filters.source_version, endpoint.base
            )
            await state.admit_search()
        try:
            data = await self.gateway.search(endpoint, current.seconds, target)
        except ApplicationError as exc:
            if exc.status == 429 and exc.headers:
                await state.backoff(int(exc.headers["Retry-After"]))
            raise
        result = SearchCount(
            source_id=filters.source_id,
            source_version=filters.source_version,
            disease_id=filters.disease_id,
            disease_version=filters.disease_version,
            host=endpoint.host,
            queried_at=datetime.now(UTC),
            hit_count=data["hitCount"],
            effective_query=current.query,
        )
        if size:
            try:
                items = articles(data, result, size)
                mark = data.get("nextCursorMark") if items else None
                next_token, fingerprint, repeated = codec.issue(mark, scope, previous)
                result = SearchPage(
                    **result.model_dump(),
                    items=items,
                    page_size=size,
                    next_cursor=next_token,
                    cursor_fingerprint=fingerprint,
                    cursor_repeated=repeated,
                )
            except (ValueError, RecursionError):
                raise bad_response() from None
        async with self._session() as session:
            if current != await self._snapshot(session, filters, phrases, returning=True):
                raise changed()
        return result
