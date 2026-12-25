from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError
from app.modules.auth.service import Authentication, unavailable
from app.modules.auth.tokens import Principal
from app.modules.operation_logs import repository
from app.modules.operation_logs.events import (
    DEFINITIONS,
    MODULES,
    AccountChange,
    CreatedAdmin,
    DirectoryChange,
    DiseaseChange,
    FailureDetail,
    InstitutionSnapshot,
    MembershipChange,
    SourceChange,
    parse_details,
)
from app.modules.operation_logs.schema import (
    LogDetail,
    LogFilters,
    LogPage,
    LogQuery,
    LogRow,
    LogSummary,
    ModuleCount,
    OperationDefinition,
    RecentOperator,
)


def _log_row(row: RowMapping) -> LogRow:
    return LogRow.model_validate({**row, "module": DEFINITIONS[row["action"]].module})


@dataclass(frozen=True)
class History:
    sessions: async_sessionmaker[AsyncSession]
    visible_operator: int | None

    def definitions(self) -> list[OperationDefinition]:
        return [
            OperationDefinition(
                module=d.module, module_name=MODULES[d.module], action=d.action, name=d.name
            )
            for d in DEFINITIONS.values()
        ]

    async def page(self, query: LogQuery) -> LogPage:
        try:
            async with self.sessions() as session:
                total, upper, rows = await repository.page(session, self.visible_operator, query)
        except (SQLAlchemyError, OSError, TimeoutError):
            raise unavailable() from None
        return LogPage(
            items=[_log_row(row) for row in rows],
            total=total,
            page=query.page,
            page_size=query.page_size,
            snapshot_id=str(upper) if upper is not None else None,
        )

    async def summary(self, query: LogFilters) -> LogSummary:
        try:
            async with self.sessions() as session:
                upper, groups, recent = await repository.summary(
                    session, self.visible_operator, query
                )
        except (SQLAlchemyError, OSError, TimeoutError):
            raise unavailable() from None

        counts: Counter[str] = Counter()
        successes = 0
        for row in groups:
            counts[DEFINITIONS[row["action"]].module] += row["count"]
            if row["success"]:
                successes += row["count"]
        total = counts.total()
        return LogSummary(
            total=total,
            success_count=successes,
            failure_count=total - successes,
            top_modules=[
                ModuleCount(module=code, module_name=MODULES[code], count=counts[code])
                for code in sorted(counts, key=lambda code: (-counts[code], code))[:5]
            ],
            recent_operators=[
                RecentOperator(
                    operator_id=str(row["operator_id"]),
                    operator_name=row["operator_name"],
                    last_operated_at=row["created_at"],
                    count=row["count"],
                )
                for row in recent
            ],
            snapshot_id=str(upper) if upper is not None else None,
            updated_at=datetime.now(UTC),
        )

    async def detail(self, log_id: int) -> LogDetail:
        try:
            async with self.sessions() as session:
                row = await repository.detail(session, self.visible_operator, log_id)
        except (SQLAlchemyError, OSError, TimeoutError):
            raise unavailable() from None
        if row is None:
            raise ApplicationError(404, "OPERATION_LOG_NOT_FOUND", "操作日志不存在")
        details = parse_details(row["action"], row["success"], row["details"])
        return LogDetail(
            **_log_row(row).model_dump(),
            request_id=row["request_id"],
            details=details if isinstance(details, CreatedAdmin | FailureDetail) else None,
            account=details if isinstance(details, AccountChange) else None,
            membership=details if isinstance(details, MembershipChange) else None,
            directory=details if isinstance(details, DirectoryChange) else None,
            disease=details if isinstance(details, DiseaseChange) else None,
            source=details if isinstance(details, SourceChange) else None,
            institution=details if isinstance(details, InstitutionSnapshot) else None,
        )


async def open_history(auth: Authentication, user: Principal) -> History:
    await auth.require_admin(user)
    if auth.sessions is None:
        raise unavailable()
    # Current policy: every active administrator. Restrict before hospital onboarding.
    return History(auth.sessions, visible_operator=None)
