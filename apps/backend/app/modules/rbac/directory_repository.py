from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rbac.model import Department, Role, RolePermission, UserDepartment, UserRole
from app.modules.rbac.schema import DirectoryQuery, RoleQuery


async def get[T: Department | Role](
    session: AsyncSession, model: type[T], uid: int, lock: bool
) -> T | None:
    return await session.get(model, uid, with_for_update=lock)


async def save(session: AsyncSession, item: Department | Role) -> None:
    session.add(item)
    await session.flush()
    await session.refresh(item)


async def remove(session: AsyncSession, item: Department | Role) -> None:
    await session.delete(item)


async def page[T: (Department, Role)](
    session: AsyncSession, model: type[T], q: DirectoryQuery
) -> tuple[int, list[T]]:
    stmt = select(model)
    if q.status is not None:
        stmt = stmt.where(model.status == q.status)
    if isinstance(q, RoleQuery) and q.department_id:
        stmt = stmt.where(Role.department_id == int(q.department_id))
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    offset = (q.page - 1) * q.page_size
    if offset >= total:
        return total, []
    return total, list(
        await session.scalars(stmt.order_by(model.id).offset(offset).limit(q.page_size))
    )


async def occupied(session: AsyncSession, entry: Department | Role) -> bool:
    if isinstance(entry, Department):
        members, roles = await counts(session, entry.id)
        return bool(members or roles)
    return bool(
        await session.scalar(select(UserRole.user_id).where(UserRole.role_id == entry.id).limit(1))
    )


async def counts(session: AsyncSession, did: int) -> tuple[int, int]:
    members = await session.scalar(
        select(func.count()).select_from(UserDepartment).where(UserDepartment.department_id == did)
    )
    roles = await session.scalar(
        select(func.count()).select_from(Role).where(Role.department_id == did)
    )
    return members or 0, roles or 0


async def duplicate(session: AsyncSession, entry: Department | Role, name: str) -> bool:
    if isinstance(entry, Role):
        stmt = select(Role.id).where(Role.department_id == entry.department_id, Role.name == name)
    else:
        stmt = select(Department.id).where(Department.name == name)
    found = await session.scalar(stmt)
    return found is not None and found != entry.id


async def codes(session: AsyncSession, rid: int) -> set[str]:
    return set(
        await session.scalars(
            select(RolePermission.permission_code).where(RolePermission.role_id == rid)
        )
    )


async def replace(session: AsyncSession, rid: int, added: set[str], removed: set[str]) -> None:
    if removed:
        await session.execute(
            delete(RolePermission).where(
                RolePermission.role_id == rid, RolePermission.permission_code.in_(removed)
            )
        )
    session.add_all(RolePermission(role_id=rid, permission_code=c) for c in sorted(added))
    await session.flush()
