from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.literature.model import LiteratureDisease as Disease
from app.modules.literature.schema import DiseaseCreate, DiseaseQuery


async def page(session: AsyncSession, query: DiseaseQuery) -> tuple[int, list[Disease]]:
    total = await session.scalar(select(func.count()).select_from(Disease))
    statement = (
        select(Disease)
        .order_by(Disease.name_zh, Disease.id)
        .offset((query.page - 1) * query.page_size)
        .limit(query.page_size)
    )
    return total or 0, list(await session.scalars(statement))


async def lock(session: AsyncSession, disease_id: int) -> Disease | None:
    return await session.get(Disease, disease_id, with_for_update=True)


async def enabled(session: AsyncSession) -> list[Disease]:
    statement = select(Disease).where(Disease.enabled == 1).order_by(Disease.name_zh, Disease.id)
    return list(await session.scalars(statement))


async def insert(session: AsyncSession, data: DiseaseCreate, actor: int) -> Disease:
    now = datetime.now(UTC).replace(tzinfo=None)
    row = Disease(**data.model_dump(), version=1, updated_by=actor, created_at=now, updated_at=now)
    session.add(row)
    await session.flush()
    return row


async def save(session: AsyncSession, row: Disease, data: DiseaseCreate, actor: int) -> None:
    row.name_zh = data.name_zh
    row.name_en = data.name_en
    row.keywords = data.keywords
    row.aliases = data.aliases.model_dump()
    row.enabled = int(data.enabled)
    row.updated_by = actor
    row.updated_at = datetime.now(UTC).replace(tzinfo=None)
    row.version += 1
    await session.flush()
