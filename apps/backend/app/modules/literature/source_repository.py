from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.literature.model import LiteratureSource


async def all_sources(session: AsyncSession) -> list[LiteratureSource]:
    statement = select(LiteratureSource).order_by(LiteratureSource.id)
    return list(await session.scalars(statement))


async def get(session: AsyncSession, source_id: int, *, lock: bool) -> LiteratureSource | None:
    return await session.get(LiteratureSource, source_id, with_for_update=lock)


async def save(session: AsyncSession, row: LiteratureSource, actor: int) -> None:
    row.updated_at = datetime.now(UTC).replace(tzinfo=None)
    row.updated_by = actor
    row.version += 1
    await session.flush()
