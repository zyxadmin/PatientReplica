from sqlalchemy import ColumnElement, RowMapping, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.operation_logs.events import DEFINITIONS
from app.modules.operation_logs.model import OperationLog as Log
from app.modules.operation_logs.schema import LogFilters, LogQuery

_FIELDS = (
    Log.id,
    Log.operator_id,
    Log.operator_name,
    Log.ip_address,
    Log.action,
    Log.success,
    Log.created_at,
)


def _scope(visible_operator: int | None) -> list[ColumnElement[bool]]:
    return [] if visible_operator is None else [Log.operator_id == visible_operator]


def _filters(visible_operator: int | None, query: LogFilters) -> list[ColumnElement[bool]]:
    filters = _scope(visible_operator)
    if query.snapshot_id:
        filters.append(Log.id <= int(query.snapshot_id))
    if query.operator_id:
        filters.append(Log.operator_id == int(query.operator_id))
    if query.module:
        filters.append(
            Log.action.in_([d.action for d in DEFINITIONS.values() if d.module == query.module])
        )
    if query.action:
        filters.append(Log.action == query.action)
    if query.success is not None:
        filters.append(Log.success == query.success)
    if query.created_at_start:
        filters.append(Log.created_at >= query.created_at_start.replace(tzinfo=None))
    if query.created_at_end:
        filters.append(Log.created_at < query.created_at_end.replace(tzinfo=None))

    return filters


async def page(
    session: AsyncSession, visible_operator: int | None, query: LogQuery
) -> tuple[int, int | None, list[RowMapping]]:
    filters = _filters(visible_operator, query)
    total, upper = (
        await session.execute(select(func.count(), func.max(Log.id)).where(*filters))
    ).one()
    offset = (query.page - 1) * query.page_size
    if offset >= total:
        return total, upper, []
    stmt = (
        select(*_FIELDS)
        .where(*filters, Log.id <= upper)
        .order_by(Log.created_at.desc(), Log.id.desc())
        .offset(offset)
        .limit(query.page_size)
    )
    return total, upper, list((await session.execute(stmt)).mappings())


async def summary(
    session: AsyncSession, visible_operator: int | None, query: LogFilters
) -> tuple[int | None, list[RowMapping], list[RowMapping]]:
    filters = _filters(visible_operator, query)
    grouped = (
        select(
            Log.action, Log.success, func.count().label("count"), func.max(Log.id).label("upper_id")
        )
        .where(*filters)
        .group_by(Log.action, Log.success)
    )
    groups = list((await session.execute(grouped)).mappings())
    if not groups:
        return None, [], []
    upper = max(row["upper_id"] for row in groups)

    # Rank inside the filtered snapshot so a later rename cannot change the displayed name.
    ranked = (
        select(
            Log.id,
            Log.operator_id,
            Log.operator_name,
            Log.created_at,
            func.count().over(partition_by=Log.operator_id).label("count"),
            func.row_number()
            .over(partition_by=Log.operator_id, order_by=(Log.created_at.desc(), Log.id.desc()))
            .label("rn"),
        )
        .where(*filters, Log.id <= upper)
        .subquery()
    )
    recent = (
        select(ranked.c.operator_id, ranked.c.operator_name, ranked.c.created_at, ranked.c["count"])
        .where(ranked.c.rn == 1)
        .order_by(ranked.c.created_at.desc(), ranked.c.id.desc())
        .limit(5)
    )
    return upper, groups, list((await session.execute(recent)).mappings())


async def detail(
    session: AsyncSession, visible_operator: int | None, log_id: int
) -> RowMapping | None:
    stmt = select(*_FIELDS, Log.request_id, Log.details).where(
        *_scope(visible_operator), Log.id == log_id
    )
    return (await session.execute(stmt)).mappings().one_or_none()
