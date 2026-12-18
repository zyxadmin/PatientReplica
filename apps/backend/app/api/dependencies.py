import hmac
import os
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request, Response
from fastapi.security import APIKeyCookie
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.auth import service
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.recorder import Recorder, source_address

SESSION_COOKIE = "__Host-pr_session"
LOCAL_COOKIE = "pr_session_dev"
_cookie = APIKeyCookie(name=SESSION_COOKIE, scheme_name="AdminSession", auto_error=False)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession] | None:
    factory: async_sessionmaker[AsyncSession] | None = request.app.state.sessions
    return factory


def authentication(request: Request) -> service.Authentication:
    auth: service.Authentication | None = request.app.state.auth
    if auth is None:
        raise service.unavailable()
    return auth


def recorder(request: Request) -> Recorder:
    return Recorder(
        request.app.state.operation_publisher,
        request.state.request_id,
        source_address(
            request.client.host if request.client else None,
            request.app.state.settings.app_env,
            os.getenv("PR_TRUSTED_PROXY_IP"),
        ),
    )


def local_cookie(request: Request) -> bool:
    return (
        request.app.state.settings.app_env == "development"
        and request.url.scheme == "http"
        and request.url.hostname in {"127.0.0.1", "localhost", "::1"}
    )


async def principal(request: Request, raw: Annotated[str | None, Depends(_cookie)]) -> Principal:
    if local_cookie(request):
        raw = request.cookies.get(LOCAL_COOKIE)
    if not raw:
        raise service.unauthorized()
    verified = authentication(request).keys.verify(raw)
    if verified is None:
        raise service.unauthorized()
    return verified


def trusted_origin(request: Request, settings: Settings) -> str:
    origins = request.headers.getlist("origin")
    if len(origins) == 1 and origins[0] in settings.trusted_origins:
        return origins[0]
    referers = request.headers.getlist("referer")
    hosts = request.headers.getlist("host")
    if not origins and len(referers) == 1 and len(hosts) == 1:
        try:
            parts = urlsplit(referers[0])
            source = f"{parts.scheme}://{parts.netloc}"
            if source in settings.trusted_origins and parts.scheme == request.scope["scheme"]:
                # Bind the fallback to the actual request authority. Only an explicit
                # default port is equivalent to an omitted one.
                default_port = 443 if parts.scheme == "https" else 80
                expected = parts.netloc.lower()
                authorities = {expected}
                if parts.port is None:
                    authorities.add(f"{expected}:{default_port}")
                elif parts.port == default_port:
                    authorities.add(expected.removesuffix(f":{default_port}"))
                if hosts[0].lower() in authorities:
                    return source
        except ValueError:
            pass
    raise ApplicationError(
        403, "AUTH_FORBIDDEN", "请求来源不受信任", headers={"Cache-Control": "no-store"}
    )


def require_json(request: Request) -> None:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "请使用 JSON 请求")


def verify_csrf(
    request: Request, auth: service.Authentication, user: Principal, csrf: str | None
) -> None:
    if not (
        csrf
        and csrf.isascii()
        and len(request.headers.getlist("x-csrf-token")) == 1
        and hmac.compare_digest(csrf, auth.keys.csrf(user))
    ):
        raise ApplicationError(403, "AUTH_FORBIDDEN", "请求校验失败")


async def write_principal(
    request: Request, user: Annotated[Principal, Depends(principal)]
) -> Principal:
    auth = authentication(request)
    trusted_origin(request, auth.settings)
    verify_csrf(request, auth, user, request.headers.get("x-csrf-token"))
    return user


def clear_session(request: Request) -> Response:
    secure = not local_cookie(request)
    name = SESSION_COOKIE if secure else LOCAL_COOKIE
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(name, httponly=True, secure=secure, samesite="lax", path="/")
    return response
