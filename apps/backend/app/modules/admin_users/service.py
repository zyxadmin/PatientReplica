import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import security
from app.core.exceptions import ApplicationError
from app.modules.admin_users import memberships, repository
from app.modules.admin_users.model import AdminUser
from app.modules.admin_users.schema import (
    AdminDetail,
    AdminEdit,
    AdminOption,
    AdminPage,
    AdminProfile,
    AdminQuery,
    AdminRow,
    AdminStatus,
    Affiliation,
    CreatedUser,
    Membership,
    OptionQuery,
    PasswordChange,
    Registration,
)
from app.modules.auth.service import (
    Authentication,
    check_limit,
    forbidden,
    unauthorized,
    unavailable,
)
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.events import (
    CHANGE_PASSWORD,
    CREATE,
    DISABLE,
    ENABLE,
    GRANT,
    MEMBER,
    REVOKE,
    UPDATE,
)
from app.modules.operation_logs.recorder import Recorder


def _changed() -> ApplicationError:
    return ApplicationError(409, "ACCOUNT_CHANGED", "账号状态已变化，请重新登录")


@dataclass
class ManagementWrite:
    actor: AdminUser
    log: Recorder
    actions: dict[str, dict[str, object] | None]

    @asynccontextmanager
    async def transaction(
        self, auth: Authentication, user: Principal, target: int | None = None
    ) -> AsyncIterator[tuple[AsyncSession, AdminUser | None]]:
        if auth.sessions is None:
            raise unavailable()
        async with self.log.transaction(auth.sessions) as session:
            # Serialize on existing administrators without locking insertion gaps.
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            admins = await repository.lock_active_admins(session)
            ids = {user.user_id}
            if target is not None:
                ids.add(target)
            accounts = await repository.lock_accounts(session, ids)
            current = accounts.get(user.user_id)
            if current is None or current.status != 1 or current.password_version != user.version:
                raise _changed() if target is None else unauthorized()
            if not current.is_admin or current.id not in admins:
                raise forbidden()
            self.actor.real_name = current.real_name
            self.log.actor = (current.id, current.real_name)
            if target is not None and target not in accounts:
                raise ApplicationError(404, "ADMIN_USER_NOT_FOUND", "账号不存在")
            if target == current.id and (DISABLE in self.actions or REVOKE in self.actions):
                if len(admins) == 1:
                    raise ApplicationError(409, "LAST_ACTIVE_ADMIN", "至少保留一名有效管理员")
                raise ApplicationError(
                    409, "SELF_ADMIN_CHANGE_FORBIDDEN", "不能停用自己或撤销自己的管理员身份"
                )
            yield session, accounts[target] if target is not None else None


@asynccontextmanager
async def management_write(
    auth: Authentication,
    user: Principal,
    log: Recorder,
    actions: dict[str, dict[str, object] | None],
) -> AsyncIterator[ManagementWrite]:
    log.attempts = tuple(actions)
    write = ManagementWrite(await auth.require_admin(user, log), log, actions)
    try:
        yield write
    except (RedisError, SQLAlchemyError, TimeoutError, OSError) as exc:
        errno = (
            exc.orig.args[0] if isinstance(exc, DBAPIError) and exc.orig and exc.orig.args else None
        )
        if errno in (1205, 1213):
            raise ApplicationError(409, "WRITE_CONFLICT", "并发写入冲突，请刷新后重试") from None
        if isinstance(exc, IntegrityError):
            field = repository.duplicate_field(exc)
            if field:
                raise ApplicationError(
                    409, f"{field.upper()}_CONFLICT", "账号资料已被使用"
                ) from None
        raise unavailable() from None
    else:
        for action, details in write.actions.items():
            log.result(action, write.actor.id, write.actor.real_name, True, details)


async def _save_memberships(
    session: AsyncSession, uid: int, items: list[Membership]
) -> dict[str, object] | None:
    departments = {int(m.department_id) for m in items}
    roles = {(int(m.department_id), int(r)) for m in items for r in m.role_ids}
    # The common administrator lock serializes all membership writers.
    previous, assigned = await memberships.current(session, uid)
    groups, positions = await memberships.lock_targets(
        session, previous | departments, {rid for _, rid in roles | assigned}
    )
    if await memberships.current(session, uid, lock=True) != (previous, assigned):
        raise ApplicationError(409, "WRITE_CONFLICT", "归属已变化，请刷新后重试")
    joined, left = departments - previous, previous - departments
    added, removed = roles - assigned, assigned - roles
    for did in departments:
        if did not in groups or (did in joined and not groups[did].status):
            raise ApplicationError(422, "INVALID_DEPARTMENT", "不能分配不存在或停用的部门")
    for did, rid in roles:
        role = positions.get(rid)
        if (
            role is None
            or role.department_id != did
            or ((did, rid) in added and (not role.status or not groups[did].status))
        ):
            raise ApplicationError(422, "INVALID_ROLE", "角色不存在、已停用、所属部门停用或不匹配")
    if not (joined or left or added or removed):
        return None
    await memberships.apply(session, uid, joined, left, added, removed)
    return {
        "id": str(uid),
        "added_departments": list(map(str, sorted(joined))),
        "removed_departments": list(map(str, sorted(left))),
        "added_roles": [str(r) for _, r in sorted(added)],
        "removed_roles": [str(r) for _, r in sorted(removed)],
    }


async def _detail(session: AsyncSession, uid: int) -> AdminDetail:
    row = await repository.query_detail(session, uid)
    if row is None:
        raise ApplicationError(404, "ADMIN_USER_NOT_FOUND", "管理员不存在")
    groups = await memberships.details(session, uid)
    return AdminDetail.model_validate(
        {
            **row,
            "memberships": groups,
            "departments": [
                Affiliation(id=g.department_id, name=g.department_name, status=g.status)
                for g in groups
            ],
        }
    )


async def create_user(
    auth: Authentication, user: Principal, data: Registration, log: Recorder
) -> CreatedUser:
    settings = auth.settings
    attempts: dict[str, dict[str, object] | None] = {CREATE: None}
    if data.is_admin:
        attempts[GRANT] = None
    if data.memberships:
        attempts[MEMBER] = None
    async with management_write(auth, user, log, attempts) as write:
        check_limit(
            await auth.guard.hit(
                "register",
                str(user.user_id),
                settings.registration_limit,
                settings.registration_window_seconds,
            )
        )
        if not await auth.guard.consume(
            "register", user.jti, str(data.captcha_id), data.captcha_code
        ):
            raise ApplicationError(400, "CAPTCHA_INVALID", "验证码无效，请刷新后重试")
        initial = security.generate_initial_password()
        async with auth.password_slots:
            encoded = await asyncio.to_thread(security.hash_password, initial)
        async with write.transaction(auth, user) as (session, _):
            account = AdminUser(
                username=data.username,
                real_name=data.real_name,
                phone=data.phone,
                email=data.email,
                password_hash=encoded,
                created_by=user.user_id,
                is_admin=data.is_admin,
            )
            created_id = str(await repository.add(session, account))
            delta = (
                await _save_memberships(session, account.id, data.memberships)
                if data.memberships
                else None
            )
        if delta:
            write.actions[MEMBER] = delta
        write.actions[CREATE] = {
            "id": created_id,
            "username": data.username,
            "real_name": data.real_name,
        }
        if data.is_admin:
            write.actions[GRANT] = {"id": created_id, "is_admin": True}
    return CreatedUser(id=created_id, username=data.username, initial_password=initial)


def _actions(uid: int, changes: dict[str, object]) -> dict[str, dict[str, object] | None]:
    actions: dict[str, dict[str, object] | None] = {}
    fields = sorted(changes.keys() & {"real_name", "phone", "email"})
    if fields:
        actions[UPDATE] = {"id": str(uid), "changed_fields": fields}
    if "is_admin" in changes:
        actions[GRANT if changes["is_admin"] else REVOKE] = {
            "id": str(uid),
            "is_admin": changes["is_admin"],
        }
    if "status" in changes:
        actions[ENABLE if changes["status"] else DISABLE] = {
            "id": str(uid),
            "status": changes["status"],
        }
    return actions


async def update_user(
    auth: Authentication, user: Principal, uid: int, data: AdminEdit | AdminStatus, log: Recorder
) -> AdminDetail:
    changes = data.model_dump(exclude_unset=True, exclude={"version", "memberships"})
    items = data.memberships if isinstance(data, AdminEdit) else None
    attempts = _actions(uid, changes)
    if items is not None:
        attempts[MEMBER] = None
    async with management_write(auth, user, log, attempts) as write:
        async with write.transaction(auth, user, uid) as (session, target):
            assert target is not None
            if target.version != data.version:
                raise ApplicationError(409, "VERSION_CONFLICT", "账号已更新，请刷新后重试")
            changed = {k: v for k, v in changes.items() if getattr(target, k) != v}
            if changed:
                for key, value in changed.items():
                    setattr(target, key, value)
                target.version += 1
                if changed.get("status") == 0:
                    target.password_version += 1
                await session.flush()
            delta = await _save_memberships(session, uid, items) if items is not None else None
            if delta and not changed:
                target.version += 1
                await session.flush()
            result = await _detail(session, uid)
        write.actions = _actions(uid, changed)
        if delta:
            write.actions[MEMBER] = delta
        return result


async def change_password(
    auth: Authentication, user: Principal, data: PasswordChange, log: Recorder
) -> None:
    account = await auth.require_account(user)
    log.actor = (account.id, account.real_name)
    log.attempts = (CHANGE_PASSWORD,)
    if auth.sessions is None:
        raise unavailable()
    settings = auth.settings
    try:
        check_limit(
            await auth.guard.hit(
                "password",
                str(user.user_id),
                settings.password_change_limit,
                settings.password_change_window_seconds,
            )
        )
        current = data.current_password.get_secret_value()
        new = data.new_password.get_secret_value()
        async with auth.password_slots:
            if not await asyncio.to_thread(
                security.verify_password, current, account.password_hash
            ):
                raise ApplicationError(403, "CURRENT_PASSWORD_INVALID", "当前密码错误")
            if new == current:
                raise ApplicationError(400, "PASSWORD_UNCHANGED", "请设置不同的新密码")
            encoded = await asyncio.to_thread(security.hash_password, new)
        async with log.transaction(auth.sessions) as session:
            if not await repository.replace_password(session, user.user_id, user.version, encoded):
                raise _changed()
    except (RedisError, SQLAlchemyError, TimeoutError, OSError):
        raise unavailable() from None
    log.success(CHANGE_PASSWORD, user.user_id, account.real_name)


async def get_my_profile(auth: Authentication, user: Principal) -> AdminProfile:
    account = await auth.require_account(user)
    return AdminProfile.model_validate(account, from_attributes=True)


@dataclass(frozen=True)
class AdminDirectory:
    sessions: async_sessionmaker[AsyncSession]

    @asynccontextmanager
    async def _query_session(self) -> AsyncIterator[AsyncSession]:
        try:
            async with self.sessions() as session:
                yield session
        except (SQLAlchemyError, TimeoutError, OSError):
            raise unavailable() from None

    async def list_users(self, query: AdminQuery) -> AdminPage[AdminRow]:
        async with self._query_session() as session:
            total, rows = await repository.query_page(session, query)
            groups = await memberships.summaries(session, [row["id"] for row in rows])
        return AdminPage[AdminRow](
            items=[
                AdminRow.model_validate({**row, "departments": groups[row["id"]]}) for row in rows
            ],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    async def list_options(self, query: OptionQuery) -> AdminPage[AdminOption]:
        async with self._query_session() as session:
            total, rows = await repository.query_page(session, query)
        return AdminPage[AdminOption](
            items=[AdminOption.model_validate(row) for row in rows],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    async def get_user(self, user_id: int) -> AdminDetail:
        async with self._query_session() as session:
            return await _detail(session, user_id)


async def open_directory(auth: Authentication, user: Principal) -> AdminDirectory:
    # Every active administrator may read the full directory, including disabled accounts.
    await auth.require_admin(user)
    if auth.sessions is None:
        raise unavailable()
    return AdminDirectory(auth.sessions)
