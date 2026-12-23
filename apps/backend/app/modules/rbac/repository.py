from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rbac.model import Department, Role, RolePermission, UserDepartment, UserRole


async def grants_for(
    session: AsyncSession, user_id: int, *, lock: bool = False
) -> dict[int, set[str]]:
    query = (
        select(UserRole.role_id, RolePermission.permission_code)
        .select_from(UserDepartment)
        .join(
            UserRole,
            and_(
                UserDepartment.user_id == UserRole.user_id,
                UserDepartment.department_id == UserRole.department_id,
            ),
        )
        .join(Department, Department.id == UserDepartment.department_id)
        .join(Role, and_(Role.id == UserRole.role_id, Role.department_id == UserRole.department_id))
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(UserDepartment.user_id == user_id, Department.status == 1, Role.status == 1)
    )
    if lock:
        # Current read. Keep the membership, department, role and grant stable until commit.
        query = query.with_for_update(read=True)
    grants: dict[int, set[str]] = {}
    for role, code in await session.execute(query):
        grants.setdefault(role, set()).add(code)
    return grants
