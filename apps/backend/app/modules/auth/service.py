import asyncio
import base64
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import security
from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.core.logging import logger
from app.integrations.redis_guard import Purpose, RedisGuard
from app.modules.admin_users import repository
from app.modules.admin_users.model import AdminUser
from app.modules.auth import captcha
from app.modules.auth.schema import CaptchaImage, Identity, Login
from app.modules.auth.tokens import KeyRing, Principal
from app.modules.operation_logs.events import LOGIN, LOGOUT
from app.modules.operation_logs.recorder import Recorder


def unavailable() -> ApplicationError:
    return ApplicationError(
        503,
        "AUTH_DEPENDENCY_UNAVAILABLE",
        "认证服务暂不可用",
        headers={"Cache-Control": "no-store"},
    )


def check_limit(retry: int) -> None:
    if retry:
        raise ApplicationError(
            429,
            "COMMON_RATE_LIMITED",
            "请求过于频繁，请稍后重试",
            headers={"Retry-After": str(retry), "Cache-Control": "no-store"},
        )


def _binding(current: str | None, secret: bytes) -> str:
    # Accept only server-issued bindings. Keep one browser's key stable on refresh.
    def sign(nonce: str) -> str:
        return hmac.digest(secret, b"login-binding:" + nonce.encode(), "sha256").hex()

    if current and len(current) == 108 and current.isascii():
        nonce, _, signature = current.partition(".")
        if len(nonce) == 43 and hmac.compare_digest(sign(nonce), signature):
            return current
    nonce = secrets.token_urlsafe(32)
    return f"{nonce}.{sign(nonce)}"


async def create_login_captcha(
    settings: Settings,
    guard: RedisGuard,
    source: str,
    current: str | None,
    render_slots: asyncio.Semaphore,
) -> tuple[CaptchaImage, str]:
    if settings.captcha_secret is None:
        raise unavailable()
    binding = _binding(current, settings.captcha_secret.get_secret_value().encode())
    try:
        for scope, subject, limit in (
            ("captcha:login:source", source, settings.captcha_source_limit),
            ("captcha:login:binding", binding, settings.captcha_binding_limit),
        ):
            retry = await guard.hit(scope, subject, limit, settings.captcha_window_seconds)
            check_limit(retry)
        image = await _issue_image(settings, guard, "login", binding, render_slots)
    except (RedisError, TimeoutError, OSError):
        raise unavailable() from None
    return image, binding


async def _issue_image(
    settings: Settings,
    guard: RedisGuard,
    purpose: Purpose,
    binding: str,
    render_slots: asyncio.Semaphore,
) -> CaptchaImage:
    code = captcha.generate_code()
    async with render_slots:
        png = await asyncio.to_thread(captcha.render_png, code)
    challenge = await guard.issue(purpose, binding, code)
    return CaptchaImage(
        captcha_id=UUID(challenge),
        image_base64=base64.b64encode(png).decode("ascii"),
        expires_in=settings.captcha_ttl_seconds,
    )


def forbidden() -> ApplicationError:
    return ApplicationError(
        403, "AUTH_FORBIDDEN", "无权访问", headers={"Cache-Control": "no-store"}
    )


def unauthorized() -> ApplicationError:
    return ApplicationError(401, "AUTH_UNAUTHORIZED", "请重新登录")


@dataclass(repr=False)
class Authentication:
    settings: Settings
    keys: KeyRing
    sessions: async_sessionmaker[AsyncSession] | None
    guard: RedisGuard
    dummy_hash: str
    password_slots: asyncio.Semaphore

    def _identity(self, account: AdminUser, principal: Principal) -> Identity:
        return Identity(
            id=str(account.id),
            username=account.username,
            real_name=account.real_name,
            csrf_token=self.keys.csrf(principal),
            expires_at=datetime.fromtimestamp(principal.expires, UTC),
        )

    async def current(self, principal: Principal) -> Identity:
        return self._identity(await self.require_account(principal), principal)

    async def require_account(self, principal: Principal) -> AdminUser:
        if self.sessions is None:
            raise unavailable()
        try:
            async with self.sessions() as session:
                return await self.checked_account(session, principal)
        except (SQLAlchemyError, TimeoutError, OSError):
            raise unavailable() from None

    async def require_admin(self, principal: Principal, log: Recorder | None = None) -> AdminUser:
        account = await self.require_account(principal)
        if log is not None:
            log.actor = (account.id, account.real_name)
        if not account.is_admin:
            raise forbidden()
        return account

    async def checked_account(self, session: AsyncSession, principal: Principal) -> AdminUser:
        account = await repository.get_by_id(session, principal.user_id)
        if account is None or account.status != 1 or account.password_version != principal.version:
            raise unauthorized()
        return account

    async def registration_captcha(
        self, principal: Principal, render_slots: asyncio.Semaphore
    ) -> CaptchaImage:
        await self.require_admin(principal)
        try:
            check_limit(
                await self.guard.hit(
                    "captcha:registration",
                    str(principal.user_id),
                    self.settings.registration_captcha_limit,
                    self.settings.captcha_window_seconds,
                )
            )
            return await _issue_image(
                self.settings, self.guard, "register", principal.jti, render_slots
            )
        except (RedisError, TimeoutError, OSError):
            raise unavailable() from None

    async def record_logout(self, principal: Principal, log: Recorder) -> None:
        # Logging must not turn an otherwise valid cookie clear into an auth/DB error.
        try:
            async with asyncio.timeout(0.5):
                account = await self.require_account(principal)
        except Exception as exc:
            if not isinstance(exc, ApplicationError) or exc.status != 401:
                logger.warning(
                    "operation_log_unavailable",
                    extra={"fields": {"stage": "logout_identity", "request_id": log.request_id}},
                )
            return
        log.success(LOGOUT, account.id, account.real_name)

    async def login(
        self, data: Login, source: str, binding: str | None, log: Recorder
    ) -> tuple[Identity, str]:
        settings = self.settings
        guard = self.guard
        username = data.username
        limit = settings.login_failure_limit
        try:
            check_limit(
                await guard.hit(
                    "login", source, settings.login_source_limit, settings.login_window_seconds
                )
            )
            check_limit(await guard.login_delay(username, source, limit))
            if not binding or not await guard.consume(
                "login", binding, str(data.captcha_id), data.captcha_code
            ):
                raise ApplicationError(400, "CAPTCHA_INVALID", "验证码无效，请刷新后重试")
            if self.sessions is None:
                raise unavailable()
            # Release the connection before hashing. Issue only from the verified snapshot.
            async with self.sessions() as session:
                account = await repository.get_by_username(session, username)
            encoded = account.password_hash if account is not None else self.dummy_hash
            async with self.password_slots:
                valid = await asyncio.to_thread(
                    security.verify_password, data.password.get_secret_value(), encoded
                )
            if not valid or account is None or account.status != 1:
                check_limit(
                    await guard.login_failed(
                        username, source, limit, settings.login_failure_window_seconds
                    )
                )
                raise ApplicationError(401, "AUTH_INVALID_CREDENTIALS", "用户名或密码错误")
            await guard.login_succeeded(username, source)
        except (SQLAlchemyError, RedisError, TimeoutError, OSError):
            raise unavailable() from None
        token, principal = await asyncio.to_thread(
            self.keys.issue, account.id, account.password_version
        )
        identity = self._identity(account, principal)
        log.success(LOGIN, account.id, account.real_name)
        return identity, token
