import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import security
from app.core.exceptions import ApplicationError
from app.modules.admin_users import repository
from app.modules.admin_users.model import AdminUser
from app.modules.admin_users.schema import (
    AdminDetail,
    AdminOption,
    AdminPage,
    AdminProfile,
    AdminQuery,
    AdminRow,
    CreatedUser,
    OptionQuery,
    PasswordChange,
    Registration,
)
from app.modules.auth.service import Authentication, check_limit, unavailable
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.events import CHANGE_PASSWORD, CREATE
from app.modules.operation_logs.recorder import Recorder


def _changed() -> ApplicationError:
    return ApplicationError(409, "ACCOUNT_CHANGED", "账号状态已变化，请重新登录")


async def create_user(
    auth: Authentication, user: Principal, data: Registration, log: Recorder
) -> CreatedUser:
    await auth.require_account(user)
    if auth.sessions is None:
        raise unavailable()
    settings = auth.settings
    try:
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
        async with auth.sessions.begin() as session:
            creator_name = await repository.lock_creator(session, user.user_id, user.version)
            if creator_name is None:
                raise _changed()
            account = AdminUser(
                username=data.username,
                real_name=data.real_name,
                phone=data.phone,
                email=data.email,
                password_hash=encoded,
                created_by=user.user_id,
            )
            created_id = await repository.add(session, account)
    except IntegrityError as exc:
        field = repository.duplicate_field(exc)
        if field is None:
            raise
        raise ApplicationError(409, f"{field.upper()}_CONFLICT", "账号资料已被使用") from None
    except (RedisError, SQLAlchemyError, TimeoutError, OSError):
        raise unavailable() from None
    log.success(
        CREATE, user.user_id, creator_name, created=(created_id, data.username, data.real_name)
    )
    return CreatedUser(id=str(created_id), username=data.username, initial_password=initial)


async def change_password(
    auth: Authentication, user: Principal, data: PasswordChange, log: Recorder
) -> None:
    account = await auth.require_account(user)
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
        async with auth.sessions.begin() as session:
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
        return AdminPage[AdminRow](
            items=[AdminRow.model_validate(row) for row in rows],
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
            row = await repository.query_detail(session, user_id)
        if row is None:
            raise ApplicationError(404, "ADMIN_USER_NOT_FOUND", "管理员不存在")
        return AdminDetail.model_validate(row)


async def open_directory(auth: Authentication, user: Principal) -> AdminDirectory:
    # Every active administrator may read the full directory, including disabled accounts.
    await auth.require_account(user)
    if auth.sessions is None:
        raise unavailable()
    return AdminDirectory(auth.sessions)
