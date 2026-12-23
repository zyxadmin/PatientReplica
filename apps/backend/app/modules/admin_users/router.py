from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.dependencies import (
    authentication,
    clear_session,
    my_permissions,
    principal,
    recorder,
    require_json,
    write_principal,
)
from app.common.responses import ErrorResponse, Success
from app.modules.admin_users import service
from app.modules.admin_users.schema import (
    AdminDetail,
    AdminEdit,
    AdminId,
    AdminOption,
    AdminPage,
    AdminProfile,
    AdminQuery,
    AdminRow,
    AdminStatus,
    CreatedUser,
    OptionQuery,
    PasswordChange,
    Registration,
)
from app.modules.auth.schema import CaptchaImage
from app.modules.auth.tokens import Principal
from app.modules.rbac.service import MyPermissions

router = APIRouter(
    tags=["authentication"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {
            "model": ErrorResponse,
            "description": (
                "无权访问 AUTH_FORBIDDEN，来源不可信 AUTH_ORIGIN_FORBIDDEN，"
                "或 CSRF 校验失败 AUTH_CSRF_INVALID"
            ),
        },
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
    summary="创建账号，默认普通用户",
    description=(
        "仅管理员。校验可信来源并消费开户验证码。创建人身份不变。"
        "仅首次成功响应返回初始密码，无法再次查询。重复或并发开户可能触发验证码失效或唯一冲突。"
        "超时或 503 时结果可能未知，先按用户名查询确认，禁止自动重试。"
        "确认未创建后，重新获取验证码再提交。"
        "memberships 默认空，部门和角色须启用，非法归属返回 422。"
    ),
    openapi_extra={
        **_CSRF,
        "requestBody": {
            "content": {
                "application/json": {
                    "example": {
                        "username": "demo_user",
                        "real_name": "示例用户",
                        "phone": "13900000000",
                        "is_admin": False,
                        "memberships": [{"department_id": "1", "role_ids": ["10"]}],
                        "captcha_id": "00000000-0000-4000-8000-000000000001",
                        "captcha_code": "ab123",
                    }
                }
            }
        },
    },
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
        403: {
            "model": ErrorResponse,
            "description": ("AUTH_ORIGIN_FORBIDDEN、AUTH_CSRF_INVALID 或 CURRENT_PASSWORD_INVALID"),
        },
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


_ADMIN_ONLY: dict[int | str, dict[str, object]] = {
    403: {"model": ErrorResponse, "description": "无权访问（AUTH_FORBIDDEN）"}
}


async def _directory(
    request: Request, user: Annotated[Principal, Depends(principal)]
) -> service.AdminDirectory:
    # Resolve account state before FastAPI validates query or path parameters.
    return await service.open_directory(authentication(request), user)


Directory = Annotated[service.AdminDirectory, Depends(_directory)]


def _result[T](
    request: Request, response: Response, data: T, message: str = "查询成功"
) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


_TIME = "2026-01-01T00:00:00Z"
_SAMPLE = {
    "id": "11",
    "username": "demo_member",
    "real_name": "示例成员",
    "phone": "13900000000",
    "email": "demo@example.test",
    "status": 1,
    "is_admin": False,
    "created_by": "1",
    "created_by_name": "示例管理员",
    "created_at": _TIME,
    "version": 2,
    "departments": [
        {
            "id": "1",
            "name": "示例部门",
            "status": 1,
            "roles": [
                {"id": "10", "name": "查看概况", "status": 1},
                {"id": "11", "name": "历史角色", "status": 0},
            ],
        }
    ],
}
_SAMPLE_DETAIL = {
    **_SAMPLE,
    "departments": [{"id": "1", "name": "示例部门", "status": 1}],
    "updated_at": _TIME,
    "password_updated_at": _TIME,
    "memberships": [
        {
            "department_id": "1",
            "department_name": "示例部门",
            "status": 1,
            "roles": [
                {"id": "10", "name": "查看概况", "status": 1},
                {"id": "11", "name": "历史角色", "status": 0},
            ],
        }
    ],
}


def _sample(data: object) -> dict[str, object]:
    envelope = {"code": "SUCCESS", "message": "查询成功", "request_id": "a" * 32, "data": data}
    return {"content": {"application/json": {"example": envelope}}}


@query_router.get(
    "",
    responses={
        **_ADMIN_ONLY,
        200: _sample({"items": [_SAMPLE], "page": 1, "page_size": 10, "total": 1}),
    },
    operation_id="list_admin_users",
    summary="分页查询管理员",
    description="已登录管理员可查全部账号及完整联系方式。筛选条件取交集，"
    "部门与角色须匹配同一归属。返回各部门下实际分配的角色，无角色时为空数组。"
    "保留停用部门和角色，同值按 ID 同向排序。",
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
    responses=_ADMIN_ONLY,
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
    "/me/permissions",
    operation_id="get_my_permissions",
    summary="查询本人有效权限",
    description="当前会话可用。返回管理员标记和按权限码排序去重的有效权限，管理员拥有全部已注册权限。响应不缓存。",
)
async def get_my_permissions(
    request: Request, response: Response, access: Annotated[MyPermissions, Depends(my_permissions)]
) -> Success[MyPermissions]:
    return _result(request, response, access)


_VERSION_RULE = (
    "仅管理员。归属、编辑和启停共享目标账号的 version（1 至 4294967295）。"
    "提交当前版本，实际变更时版本加一，无变化时保持原版本。"
    "重复提交旧版本返回 409 VERSION_CONFLICT。并发冲突、超时或 503 后先重读账号详情，"
    "核对状态及版本后决定是否重新提交，禁止自动覆盖。"
)
_CHANGE_ERRORS: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "账号不存在"},
    409: {"model": ErrorResponse, "description": "版本冲突、账号保护、联系方式重复或并发写入冲突"},
}


@router.patch(
    "/admin-users/{id}",
    operation_id="update_admin_user",
    summary="编辑账号资料及管理员身份",
    description=_VERSION_RULE + "至少提交一个编辑字段，省略保留原值，仅 email 可传 null 清空。"
    "memberships 完整替换，空数组清空，已有停用关系可保留或移除，禁止新增。",
    responses=_CHANGE_ERRORS,
    openapi_extra={
        **_CSRF,
        "requestBody": {
            "content": {
                "application/json": {
                    "example": {
                        "version": 1,
                        "is_admin": False,
                        "memberships": [{"department_id": "1", "role_ids": ["10"]}],
                    }
                }
            }
        },
    },
)
async def edit_user(
    id: AdminId, data: AdminEdit, request: Request, response: Response, user: Writer
) -> Success[AdminDetail]:
    require_json(request)
    result = await service.update_user(
        authentication(request), user, int(id), data, recorder(request)
    )
    return _result(request, response, result, "更新成功")


@router.patch(
    "/admin-users/{id}/status",
    operation_id="set_admin_user_status",
    summary="启用或停用账号",
    description=_VERSION_RULE + "status 为 0 停用、1 启用。停用使旧会话失效。",
    responses=_CHANGE_ERRORS,
    openapi_extra={
        **_CSRF,
        "requestBody": {"content": {"application/json": {"example": {"version": 2, "status": 0}}}},
    },
)
async def set_status(
    id: AdminId, data: AdminStatus, request: Request, response: Response, user: Writer
) -> Success[AdminDetail]:
    require_json(request)
    result = await service.update_user(
        authentication(request), user, int(id), data, recorder(request)
    )
    return _result(request, response, result, "更新成功")


@query_router.get(
    "/{id}",
    operation_id="get_admin_user",
    summary="查询管理员详情",
    description="按十进制字符串 ID 查询账号，含完整联系方式、创建人和更新时间。",
    responses={
        **_ADMIN_ONLY,
        200: _sample(_SAMPLE_DETAIL),
        404: {"model": ErrorResponse, "description": "管理员不存在"},
    },
)
async def get_user(
    id: AdminId, request: Request, response: Response, directory: Directory
) -> Success[AdminDetail]:
    return _result(request, response, await directory.get_user(int(id)))
