from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response

from app.api.dependencies import (
    LOCAL_COOKIE,
    SESSION_COOKIE,
    authentication,
    clear_session,
    local_cookie,
    principal,
    recorder,
    require_json,
    trusted_origin,
    verify_csrf,
)
from app.common.responses import ErrorResponse, Success
from app.core.config import Settings
from app.modules.auth import service
from app.modules.auth.schema import CaptchaImage, Identity, Login
from app.modules.auth.tokens import LIFETIME, Principal

router = APIRouter(tags=["authentication"])


@router.post(
    "/login-captchas",
    status_code=201,
    operation_id="create_login_captcha",
    summary="获取登录图形验证码",
    description="校验 Origin 或同源 Referer，刷新后同一浏览器绑定的旧图失效。",
    responses={
        201: {
            "headers": {
                "Set-Cookie": {"description": "登录验证码临时绑定", "schema": {"type": "string"}}
            }
        },
        403: {"model": ErrorResponse, "description": "不可信来源 AUTH_ORIGIN_FORBIDDEN"},
        429: {
            "model": ErrorResponse,
            "description": "取图请求过于频繁",
            "headers": {
                "Retry-After": {"description": "建议等待秒数", "schema": {"type": "integer"}}
            },
        },
        503: {"model": ErrorResponse, "description": "验证码服务暂不可用"},
    },
)
async def login_captcha(request: Request, response: Response) -> Success[CaptchaImage]:
    settings: Settings = request.app.state.settings
    guard = request.app.state.redis_guard
    if guard is None or request.client is None:
        raise service.unavailable()
    origin = trusted_origin(request, settings)
    # Settings permits HTTP origins only for loopback development.
    secure = not (settings.app_env == "development" and origin.startswith("http://"))
    name = "__Host-pr_login_binding" if secure else "pr_login_binding_dev"
    image, binding = await service.create_login_captcha(
        settings,
        guard,
        request.client.host,
        request.cookies.get(name),
        request.app.state.render_slots,
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        name,
        binding,
        max_age=image.expires_in,
        path="/",
        secure=secure,
        httponly=True,
        samesite="strict",
    )
    return Success[CaptchaImage](
        code="SUCCESS", message="验证码已生成", data=image, request_id=request.state.request_id
    )


_COOKIE_RESPONSE = {
    "Set-Cookie": {"schema": {"type": "string"}, "description": "管理端 HttpOnly Cookie"}
}


def _result(request: Request, response: Response, data: Identity) -> Success[Identity]:
    response.headers["Cache-Control"] = "no-store"
    return Success[Identity](
        code="SUCCESS", message="成功", data=data, request_id=request.state.request_id
    )


@router.post(
    "/sessions",
    operation_id="create_session",
    summary="用户名与验证码登录",
    description="仅接受 JSON，校验可信来源与登录取图 Cookie。登录凭证固定 8 小时有效。",
    responses={
        200: {"headers": _COOKIE_RESPONSE},
        400: {"model": ErrorResponse, "description": "验证码无效"},
        401: {"model": ErrorResponse, "description": "登录凭据无效"},
        403: {"model": ErrorResponse, "description": "来源不可信 AUTH_ORIGIN_FORBIDDEN"},
        429: {
            "model": ErrorResponse,
            "description": "请求过于频繁",
            "headers": {
                "Retry-After": {"description": "建议等待秒数", "schema": {"type": "integer"}}
            },
        },
        503: {"model": ErrorResponse, "description": "认证服务暂不可用"},
    },
)
async def login(data: Login, request: Request, response: Response) -> Success[Identity]:
    auth = authentication(request)
    origin = trusted_origin(request, auth.settings)
    if request.client is None:
        raise service.unavailable()
    require_json(request)
    secure = not (local_cookie(request) and origin.startswith("http://"))
    binding = "__Host-pr_login_binding" if secure else "pr_login_binding_dev"
    identity, raw = await auth.login(
        data, request.client.host, request.cookies.get(binding), recorder(request)
    )
    response.set_cookie(
        SESSION_COOKIE if secure else LOCAL_COOKIE,
        raw,
        max_age=LIFETIME,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.delete_cookie(binding, httponly=True, secure=secure, samesite="strict", path="/")
    return _result(request, response, identity)


@router.get(
    "/sessions/current",
    operation_id="get_current_session",
    summary="获取当前登录身份",
    description="核验账号状态和密码版本，不延长有效期。",
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        503: {"model": ErrorResponse, "description": "认证服务暂不可用"},
    },
)
async def current(
    request: Request, response: Response, user: Annotated[Principal, Depends(principal)]
) -> Success[Identity]:
    data = await authentication(request).current(user)
    return _result(request, response, data)


@router.delete(
    "/sessions/current",
    operation_id="delete_current_session",
    summary="退出当前浏览器",
    description="必须来自可信页面。凭证有效时要求 X-CSRF-Token，过期或无凭证时仍可清除 Cookie。",
    status_code=204,
    responses={
        204: {"headers": _COOKIE_RESPONSE},
        403: {"model": ErrorResponse, "description": "AUTH_ORIGIN_FORBIDDEN 或 AUTH_CSRF_INVALID"},
    },
)
async def logout(
    request: Request, csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None
) -> Response:
    trusted_origin(request, request.app.state.settings)
    secure = not local_cookie(request)
    name = SESSION_COOKIE if secure else LOCAL_COOKIE
    auth: service.Authentication | None = request.app.state.auth
    if auth is not None:
        user = auth.keys.verify(request.cookies.get(name))
        if user is not None:
            verify_csrf(request, auth, user, csrf)
            response = clear_session(request)
            await auth.record_logout(user, recorder(request))
            return response
    return clear_session(request)
