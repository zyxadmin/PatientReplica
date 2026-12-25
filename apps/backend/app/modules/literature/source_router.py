from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.api.dependencies import (
    authentication,
    my_permissions,
    recorder,
    require_json,
    require_permission,
    write_principal,
)
from app.common.responses import ErrorResponse, Success
from app.core.exceptions import ApplicationError
from app.modules.auth.service import unavailable
from app.modules.auth.tokens import Principal
from app.modules.literature import permissions as perm
from app.modules.literature.schema import DiseaseId as SourceId
from app.modules.literature.source_schema import (
    ConnectionResult,
    SourceDetail,
    SourceEdit,
    Sources,
    SourceStatus,
    SourceVersion,
)
from app.modules.literature.source_service import SourceDirectory
from app.modules.rbac.service import MyPermissions

router = APIRouter(
    prefix="/literature-sources",
    tags=["literature"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "权限不足、来源或 CSRF 校验失败"},
        503: {"model": ErrorResponse, "description": "认证、来源、限频或出口不可用"},
    },
)
_CSRF = {
    "parameters": [
        {"name": "X-CSRF-Token", "in": "header", "required": True, "schema": {"type": "string"}}
    ]
}
_WRITE: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "数据源不存在"},
    409: {"model": ErrorResponse, "description": "版本冲突、测试已被替代或需重新测试"},
}
_TIMEOUT = {"model": ErrorResponse, "description": "解析、建连或读取超时"}


def _directory(request: Request, user: Principal) -> SourceDirectory:
    auth = authentication(request)
    if auth.sessions is None:
        raise unavailable()
    if request.query_params:
        raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "此操作不接受查询参数")
    return SourceDirectory(
        auth.sessions,
        user,
        request.app.state.literature_gateway,
        request.app.state.literature_redis,
    )


def _write(code: str) -> Callable[..., Awaitable[SourceDirectory]]:
    async def check(
        request: Request,
        user: Annotated[Principal, Depends(write_principal)],
        access: Annotated[MyPermissions, Depends(my_permissions)],
    ) -> SourceDirectory:
        access.require(code)
        require_json(request)
        return _directory(request, user)

    return check


def _success[T](request: Request, response: Response, data: T, message: str) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


@router.get("", operation_id="list_literature_sources", summary="查看数据源和当前版本最近测试状态")
async def list_sources(
    request: Request,
    response: Response,
    user: Annotated[Principal, Depends(require_permission(perm.VIEW))],
) -> Success[Sources]:
    result = await _directory(request, user).list_sources()
    return _success(request, response, result, "查询成功")


@router.patch(
    "/{id}",
    operation_id="update_literature_source",
    summary="按版本更新数据源配置",
    description=(
        "只提交变更字段。更换 API 地址须另有启停权限，保存时自动停用。配置变更后须重新测试。"
    ),
    openapi_extra=_CSRF,
    responses={**_WRITE, 504: _TIMEOUT},
)
async def edit_source(
    id: SourceId,
    data: SourceEdit,
    request: Request,
    response: Response,
    directory: Annotated[SourceDirectory, Depends(_write(perm.EDIT))],
    access: Annotated[MyPermissions, Depends(my_permissions)],
) -> Success[SourceDetail]:
    saved = await directory.edit(int(id), data, access, recorder(request))
    return _success(request, response, saved, "配置已保存")


@router.patch(
    "/{id}/status",
    operation_id="set_literature_source_status",
    summary="启用或停用数据源",
    description="仅当前版本最近一次成功的测试在 15 分钟内允许启用。停用无需测试。",
    openapi_extra=_CSRF,
    responses=_WRITE,
)
async def set_status(
    id: SourceId,
    data: SourceStatus,
    request: Request,
    response: Response,
    directory: Annotated[SourceDirectory, Depends(_write(perm.CHANGE_STATUS))],
) -> Success[SourceDetail]:
    saved = await directory.status(int(id), data, recorder(request))
    return _success(request, response, saved, "状态设置成功")


@router.post(
    "/{id}/test",
    operation_id="test_literature_source",
    summary="测试已保存版本的连接",
    description="只以固定公开词 COPD 测试计数协议，不会启用数据源。仅最新测试有效。",
    openapi_extra=_CSRF,
    responses={
        **_WRITE,
        429: {
            "model": ErrorResponse,
            "description": "请求过于频繁",
            "headers": {"Retry-After": {"schema": {"type": "integer"}}},
        },
        502: {"model": ErrorResponse, "description": "来源返回无效响应"},
        504: _TIMEOUT,
    },
)
async def probe_source(
    id: SourceId,
    data: SourceVersion,
    request: Request,
    response: Response,
    directory: Annotated[SourceDirectory, Depends(_write(perm.TEST))],
) -> Success[ConnectionResult]:
    result = await directory.test(int(id), data.version, recorder(request))
    return _success(request, response, result, "连接测试成功")
