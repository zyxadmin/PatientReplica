from datetime import UTC, datetime

from sqlalchemy import RowMapping, case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.medical_institutions.model import MedicalInstitution as Institution
from app.modules.medical_institutions.schema import InstitutionCreate, InstitutionQuery


async def latest_code(session: AsyncSession) -> str | None:
    return await session.scalar(select(func.max(Institution.institution_code)))


def conflict(error: IntegrityError) -> str | None:
    args = error.orig.args if error.orig else ()
    if len(args) < 2 or args[0] != 1062:
        return None
    key = str(args[1]).rpartition(" for key ")[2]
    for field in ("name", "code"):
        constraint = f"uq_medical_institution_{field}"
        if key in {f"'{constraint}'", f"'medical_institution.{constraint}'"}:
            return field
    return None


async def insert(session: AsyncSession, code: str, data: InstitutionCreate) -> Institution:
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    row = Institution(**data.model_dump(), institution_code=code, created_at=now, updated_at=now)
    session.add(row)
    await session.flush()
    return row


async def get(
    session: AsyncSession, institution_id: int, *, lock: bool = False
) -> Institution | None:
    return await session.get(Institution, institution_id, with_for_update=lock)


async def save(session: AsyncSession, row: Institution, changes: dict[str, object]) -> None:
    # Send an explicit UTC value even if two changes fall in the same second.
    await session.execute(
        update(Institution)
        .where(Institution.id == row.id)
        .values(**changes, updated_at=func.utc_timestamp())
    )
    await session.refresh(row)


async def summary(session: AsyncSession) -> RowMapping:
    statement = select(
        func.count().label("total"),
        func.count(case((Institution.status == 1, 1))).label("enabled_count"),
        func.count(case((Institution.status == 0, 1))).label("disabled_count"),
    ).select_from(Institution)
    return (await session.execute(statement)).mappings().one()


async def page(session: AsyncSession, query: InstitutionQuery) -> tuple[int, list[RowMapping]]:
    conditions = []
    for field in (
        "institution_code",
        "institution_type",
        "hospital_grade",
        "province",
        "city",
        "status",
    ):
        value = getattr(query, field)
        if value is not None:
            conditions.append(getattr(Institution, field) == value)
    if query.institution_name is not None:
        conditions.append(
            Institution.institution_name.contains(query.institution_name, autoescape=True)
        )
    total = (
        await session.scalar(select(func.count()).select_from(Institution).where(*conditions)) or 0
    )
    offset = (query.page - 1) * query.page_size
    if offset >= total:
        return total, []
    columns = (
        Institution.id,
        Institution.institution_code,
        Institution.institution_name,
        Institution.institution_type,
        Institution.hospital_grade,
        Institution.province,
        Institution.city,
        Institution.contact_name,
        Institution.contact_phone,
        Institution.status,
        Institution.created_at,
        Institution.updated_at,
    )
    result = await session.execute(
        select(*columns)
        .where(*conditions)
        .order_by(Institution.id.desc())
        .offset(offset)
        .limit(query.page_size)
    )
    return total, list(result.mappings())
