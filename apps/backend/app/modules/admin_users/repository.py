from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    RowMapping,
    Select,
    func,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.admin_users.identity import normalize_username
from app.modules.admin_users.model import AdminUser
from app.modules.admin_users.schema import AdminQuery, OptionQuery
from app.modules.rbac.model import UserDepartment, UserRole


async def get_by_username(session: AsyncSession, username: str) -> AdminUser | None:
    """Find an account by its normalized login name only."""
    try:
        key = normalize_username(username)
    except ValueError:
        return None
    result = await session.scalars(select(AdminUser).where(AdminUser.username == key))
    return result.one_or_none()


async def get_by_id(session: AsyncSession, user_id: int) -> AdminUser | None:
    return await session.get(AdminUser, user_id)


async def lock_active_admins(session: AsyncSession) -> list[int]:
    statement = (
        select(AdminUser.id)
        .with_hint(AdminUser, "FORCE INDEX (ix_admin_users_active_admin)", dialect_name="mysql")
        .where(AdminUser.is_admin == true(), AdminUser.status == 1)
        .order_by(AdminUser.id)
        .with_for_update()
    )
    return list(await session.scalars(statement))


async def lock_accounts(session: AsyncSession, ids: set[int]) -> dict[int, AdminUser]:
    # Point reads avoid a table scan locking unrelated accounts on small tables.
    accounts = {}
    for uid in sorted(ids):
        account = await session.scalar(
            select(AdminUser)
            .where(AdminUser.id == uid)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if account is not None:
            accounts[uid] = account
    return accounts


async def add(session: AsyncSession, account: AdminUser) -> int:
    session.add(account)
    await session.flush()
    return account.id


async def has_accounts(session: AsyncSession, *, lock: bool = False) -> bool:
    query = select(AdminUser.id).order_by(AdminUser.id).limit(1)
    if lock:
        query = query.with_for_update()
    return await session.scalar(query) is not None


def duplicate_field(error: IntegrityError) -> str | None:
    # MySQL 1062 ends with the key name. The duplicate value itself is untrusted.
    args = error.orig.args if error.orig else ()
    if len(args) < 2 or args[0] != 1062:
        return None
    key = str(args[1]).rpartition(" for key ")[2]
    for field in ("username", "phone", "email"):
        if key in {f"'admin_users.uq_admin_users_{field}'", f"'uq_admin_users_{field}'"}:
            return field
    return None


async def replace_password(session: AsyncSession, user_id: int, version: int, encoded: str) -> bool:
    now = datetime.now(UTC).replace(tzinfo=None)
    statement = (
        update(AdminUser)
        .where(
            AdminUser.id == user_id, AdminUser.status == 1, AdminUser.password_version == version
        )
        .values(
            password_hash=encoded,
            password_version=AdminUser.password_version + 1,
            password_updated_at=now,
            updated_at=now,
        )
    )
    result = await session.execute(statement)
    if not isinstance(result, CursorResult):
        raise RuntimeError("Missing password update row count")
    return result.rowcount == 1


_creator = aliased(AdminUser, name="creator")
_options = (AdminUser.id, AdminUser.username, AdminUser.real_name)
_summary = (
    *_options,
    AdminUser.is_admin,
    AdminUser.version,
    AdminUser.phone,
    AdminUser.email,
    AdminUser.status,
    AdminUser.created_by,
    _creator.real_name.label("created_by_name"),
    AdminUser.created_at,
)


def _filters(query: AdminQuery | OptionQuery) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if query.status is not None:
        conditions.append(AdminUser.status == query.status)
    # LOCATE treats % and _ literally, including underscores in login names.
    if isinstance(query, OptionQuery):
        if query.keyword:
            conditions.append(
                or_(
                    func.locate(query.keyword.lower(), AdminUser.username) > 0,
                    func.locate(query.keyword, AdminUser.real_name) > 0,
                )
            )
        return conditions
    if query.role_id:
        matching = select(UserRole.user_id).where(
            UserRole.user_id == AdminUser.id, UserRole.role_id == int(query.role_id)
        )
        if query.department_id:
            matching = matching.where(UserRole.department_id == int(query.department_id))
        conditions.append(matching.exists())
    elif query.department_id:
        conditions.append(
            select(UserDepartment.user_id)
            .where(
                UserDepartment.user_id == AdminUser.id,
                UserDepartment.department_id == int(query.department_id),
            )
            .exists()
        )
    if query.is_admin is not None:
        conditions.append(AdminUser.is_admin == query.is_admin)
    if query.username:
        conditions.append(func.locate(query.username.lower(), AdminUser.username) > 0)
    if query.real_name:
        conditions.append(func.locate(query.real_name, AdminUser.real_name) > 0)
    if query.phone:
        conditions.append(AdminUser.phone == query.phone)
    if query.email:
        conditions.append(AdminUser.email == query.email)
    if query.created_by:
        conditions.append(AdminUser.created_by == int(query.created_by))
    if query.created_at_start:
        conditions.append(AdminUser.created_at >= query.created_at_start.replace(tzinfo=None))
    if query.created_at_end:
        conditions.append(AdminUser.created_at < query.created_at_end.replace(tzinfo=None))
    return conditions


async def query_page(
    session: AsyncSession, query: AdminQuery | OptionQuery
) -> tuple[int, list[RowMapping]]:
    conditions = _filters(query)
    total = (
        await session.scalar(select(func.count()).select_from(AdminUser).where(*conditions)) or 0
    )
    offset = (query.page - 1) * query.page_size
    if offset >= total:
        return total, []

    statement: Select[Any]
    if isinstance(query, AdminQuery):
        statement = select(*_summary).outerjoin(_creator, _creator.id == AdminUser.created_by)
        key = AdminUser.username if query.sort_by == "username" else AdminUser.created_at
        ascending = query.sort_order == "asc"
    else:
        statement = select(*_options)
        key = AdminUser.created_at
        ascending = False
    order = (key.asc(), AdminUser.id.asc()) if ascending else (key.desc(), AdminUser.id.desc())
    result = await session.execute(
        statement.where(*conditions).order_by(*order).offset(offset).limit(query.page_size)
    )
    return total, list(result.mappings())


async def query_detail(session: AsyncSession, user_id: int) -> RowMapping | None:
    statement = (
        select(*_summary, AdminUser.updated_at, AdminUser.password_updated_at)
        .outerjoin(_creator, _creator.id == AdminUser.created_by)
        .where(AdminUser.id == user_id)
    )
    return (await session.execute(statement)).mappings().one_or_none()
