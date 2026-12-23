"""Membership reads and ordered locks inside the shared management transaction."""

from sqlalchemy import delete, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.schema import AdminDepartment, Affiliation, MembershipDetail
from app.modules.rbac.model import Department, Role, UserDepartment, UserRole


async def summaries(session: AsyncSession, ids: list[int]) -> dict[int, list[AdminDepartment]]:
    result: dict[int, list[AdminDepartment]] = {uid: [] for uid in ids}
    if not ids:
        return result
    stmt = (
        select(
            UserDepartment.user_id,
            Department.id,
            Department.name,
            Department.status,
            Role.id,
            Role.name,
            Role.status,
        )
        .select_from(UserDepartment)
        .join(Department, Department.id == UserDepartment.department_id)
        .outerjoin(
            UserRole,
            (UserRole.user_id == UserDepartment.user_id)
            & (UserRole.department_id == Department.id),
        )
        .outerjoin(Role, (Role.id == UserRole.role_id) & (Role.department_id == Department.id))
        .where(UserDepartment.user_id.in_(ids))
        .order_by(UserDepartment.user_id, Department.id, Role.id)
    )
    for uid, did, name, status, rid, title, enabled in await session.execute(stmt):
        groups = result[uid]
        if not groups or groups[-1].id != str(did):
            groups.append(AdminDepartment(id=str(did), name=name, status=status, roles=[]))
        if rid is not None:
            groups[-1].roles.append(Affiliation(id=str(rid), name=title, status=enabled))
    return result


async def details(session: AsyncSession, uid: int) -> list[MembershipDetail]:
    stmt = (
        select(Department.id, Department.name, Department.status, Role.id, Role.name, Role.status)
        .select_from(UserDepartment)
        .join(Department, Department.id == UserDepartment.department_id)
        .outerjoin(
            UserRole,
            (UserRole.user_id == UserDepartment.user_id)
            & (UserRole.department_id == Department.id),
        )
        .outerjoin(Role, (Role.id == UserRole.role_id) & (Role.department_id == Department.id))
        .where(UserDepartment.user_id == uid)
        .order_by(Department.id, Role.id)
    )
    result: dict[int, MembershipDetail] = {}
    for did, name, status, rid, title, enabled in await session.execute(stmt):
        if did not in result:
            result[did] = MembershipDetail(
                department_id=str(did), department_name=name, status=status, roles=[]
            )
        if rid is not None:
            result[did].roles.append(Affiliation(id=str(rid), name=title, status=enabled))
    return list(result.values())


async def current(
    session: AsyncSession, uid: int, *, lock: bool = False
) -> tuple[set[int], set[tuple[int, int]]]:
    departments = (
        select(UserDepartment.department_id)
        .where(UserDepartment.user_id == uid)
        .order_by(UserDepartment.department_id)
    )
    roles = (
        select(UserRole.department_id, UserRole.role_id)
        .where(UserRole.user_id == uid)
        .order_by(UserRole.department_id, UserRole.role_id)
    )
    if lock:
        departments = departments.with_for_update()
        roles = roles.with_for_update()
    return set(await session.scalars(departments)), {
        (d, r) for d, r in await session.execute(roles)
    }


async def lock_targets(
    session: AsyncSession, departments: set[int], roles: set[int]
) -> tuple[dict[int, Department], dict[int, Role]]:
    groups = {}
    positions = {}
    for did in sorted(departments):
        group = await session.get(Department, did, with_for_update=True)
        if group is not None:
            groups[did] = group
    for rid in sorted(roles):
        role = await session.get(Role, rid, with_for_update=True)
        if role is not None:
            positions[rid] = role
    return groups, positions


async def apply(
    session: AsyncSession,
    uid: int,
    joined: set[int],
    left: set[int],
    added: set[tuple[int, int]],
    removed: set[tuple[int, int]],
) -> None:
    if removed:
        await session.execute(
            delete(UserRole).where(
                UserRole.user_id == uid,
                tuple_(UserRole.department_id, UserRole.role_id).in_(sorted(removed)),
            )
        )
    if left:
        await session.execute(
            delete(UserDepartment).where(
                UserDepartment.user_id == uid, UserDepartment.department_id.in_(sorted(left))
            )
        )
    if joined:
        session.add_all(UserDepartment(user_id=uid, department_id=d) for d in sorted(joined))
        await session.flush()
    if added:
        session.add_all(UserRole(user_id=uid, department_id=d, role_id=r) for d, r in sorted(added))
        await session.flush()
