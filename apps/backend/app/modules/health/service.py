import asyncio

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApplicationError


async def require_database(
    sessions: async_sessionmaker[AsyncSession] | None, budget_seconds: int
) -> None:
    unavailable = ApplicationError(503, "DATABASE_UNAVAILABLE", "数据库暂时不可用")
    if sessions is None:
        raise unavailable
    try:
        async with asyncio.timeout(budget_seconds), sessions() as session:
            result = await session.scalar(text("SELECT 1"))
            # End the implicit transaction inside the cancellable budget.
            # AsyncSession.__aexit__ shields its own cleanup from cancellation.
            await session.rollback()
            if result != 1:
                raise unavailable
    except (SQLAlchemyError, OSError) as exc:
        raise unavailable from exc
