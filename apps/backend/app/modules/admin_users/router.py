from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.dependencies import (
    authentication,
    clear_session,
    principal,
    recorder,
    require_json,
    write_principal,
)
from app.common.responses import ErrorResponse, Success
from app.modules.admin_users import service
from app.modules.admin_users.schema import (
    AdminDetail,
    AdminId,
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
from app.modules.auth.schema import CaptchaImage
from app.modules.auth.tokens import Principal

router = APIRouter(
    tags=["authentication"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "来源或 CSRF 校验失败"},
        429: {
            "model": ErrorResponse,
            "description": "账号请求过于频繁",
            "headers": {
                "Retry-After": {"description": "建议等待秒数", "schema": {"type": "integer"}}
            },
        },
        503: {"model": ErrorResponse, "description": "认证服务暂不可用"},
    },
)
Writer = Annotated[Principal, Depends(write_principal)]

# A missing CSRF token is a forbidden request (403), not a body validation error.
_CSRF = {
    "parameters": [
        {
            "name": "X-CSRF-Token",
            "in": "header",
            "required": True,
            "schema": {"type": "string"},
            "description": "当前登录凭证对应的 csrf_token",
        }
    ]
}


@router.post(
    "/registration-captchas",
    status_code=201,
    operation_id="create_registration_captcha",
    summary="获取开户图形验证码",
    description="校验可信来源。验证码仅绑定当前登录凭证，刷新后旧图失效。",
    openapi_extra=_CSRF,
)
async def registration_captcha(
    request: Request, response: Response, user: Writer
) -> Success[CaptchaImage]:
    image = await authentication(request).registration_captcha(user, request.app.state.render_slots)
    response.headers["Cache-Control"] = "no-store"
    return Success[CaptchaImage](
        code="SUCCESS", message="验证码已生成", data=image, request_id=request.state.request_id
    )


@router.post(
    "/admin-users",
    status_code=201,
    operation_id="create_admin_user",
    summary="创建管理用户",
    description="校验可信来源并消费开户验证码。仅本次成功返回初始密码，创建人身份不变。",
    openapi_extra=_CSRF,
    responses={
        400: {"model": ErrorResponse, "description": "开户验证码无效"},
        409: {"model": ErrorResponse, "description": "用户名、手机、邮箱冲突或创建人状态变化"},
    },
)
async def create_user(
    data: Registration, request: Request, response: Response, user: Writer
) -> Success[CreatedUser]:
    require_json(request)
    created = await service.create_user(authentication(request), user, data, recorder(request))
    response.headers["Cache-Control"] = "no-store"
    return Success[CreatedUser](
        code="SUCCESS", message="开户成功", data=created, request_id=request.state.request_id
    )


@router.patch(
    "/admin-users/me/password",
    status_code=204,
    operation_id="change_own_password",
    summary="修改本人密码",
    description="校验可信来源和当前密码。修改成功后清除本端 Cookie，所有设备须重新登录。",
    openapi_extra=_CSRF,
    responses={
        204: {
            "headers": {"Set-Cookie": {"schema": {"type": "string"}, "description": "清除登录凭证"}}
        },
        400: {"model": ErrorResponse, "description": "新旧密码相同"},
        403: {"model": ErrorResponse, "description": "来源、CSRF 或当前密码校验失败"},
        409: {"model": ErrorResponse, "description": "账号状态或密码版本已变化"},
    },
)
async def change_password(data: PasswordChange, request: Request, user: Writer) -> Response:
    require_json(request)
    await service.change_password(authentication(request), user, data, recorder(request))
    return clear_session(request)


query_router = APIRouter(
    prefix="/admin-users",
    tags=["authentication"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        503: {"model": ErrorResponse, "description": "账号服务暂不可用"},
    },
)


async def _directory(
    request: Request, user: Annotated[Principal, Depends(principal)]
) -> service.AdminDirectory:
    # Resolve account state before FastAPI validates query or path parameters.
    return await service.open_directory(authentication(request), user)


Directory = Annotated[service.AdminDirectory, Depends(_directory)]


def _result[T](request: Request, response: Response, data: T) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(
        code="SUCCESS", message="查询成功", data=data, request_id=request.state.request_id
    )


@query_router.get(
    "",
    operation_id="list_admin_users",
    summary="分页查询管理员",
    description="已登录管理员可查全部账号及完整联系方式。筛选条件取交集，同值按 ID 同向排序。",
)
async def list_users(
    request: Request,
    response: Response,
    directory: Directory,
    query: Annotated[AdminQuery, Query()],
) -> Success[AdminPage[AdminRow]]:
    return _result(request, response, await directory.list_users(query))


@query_router.get(
    "/options",
    operation_id="list_admin_user_options",
    summary="分页查询管理员下拉选项",
    description="按创建时间和 ID 倒序，仅返回 ID、用户名和姓名。默认包含禁用账号。",
)
async def list_options(
    request: Request,
    response: Response,
    directory: Directory,
    query: Annotated[OptionQuery, Query()],
) -> Success[AdminPage[AdminOption]]:
    return _result(request, response, await directory.list_options(query))


@query_router.get(
    "/me",
    operation_id="get_my_admin_profile",
    summary="查询本人资料",
    description="仅按当前登录凭证读取本人资料，含完整手机号、可空邮箱和密码更新时间。",
)
async def get_my_profile(
    request: Request, response: Response, user: Annotated[Principal, Depends(principal)]
) -> Success[AdminProfile]:
    return _result(request, response, await service.get_my_profile(authentication(request), user))


@query_router.get(
    "/{id}",
    operation_id="get_admin_user",
    summary="查询管理员详情",
    description="按十进制字符串 ID 查询账号，含完整联系方式、创建人和更新时间。",
    responses={404: {"model": ErrorResponse, "description": "管理员不存在"}},
)
async def get_user(
    id: AdminId, request: Request, response: Response, directory: Directory
) -> Success[AdminDetail]:
    return _result(request, response, await directory.get_user(int(id)))
