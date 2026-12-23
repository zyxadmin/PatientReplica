from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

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
from app.modules.auth.tokens import Principal
from app.modules.medical_institutions import service
from app.modules.medical_institutions.permissions import CHANGE_STATUS, CREATE, UPDATE, VIEW
from app.modules.medical_institutions.schema import (
    InstitutionCode,
    InstitutionCreate,
    InstitutionDetail,
    InstitutionId,
    InstitutionPage,
    InstitutionQuery,
    InstitutionStatus,
    InstitutionSummary,
    InstitutionUpdate,
)
from app.modules.rbac.service import MyPermissions

router = APIRouter(
    prefix="/medical-institutions",
    tags=["medical_institutions"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "无权访问（AUTH_FORBIDDEN）"},
        503: {"model": ErrorResponse, "description": "认证或医疗机构服务不可用"},
    },
)
_CSRF = {
    "parameters": [
        {
            "name": "X-CSRF-Token",
            "in": "header",
            "required": True,
            "schema": {"type": "string"},
            "description": "当前会话的 csrf_token",
        }
    ]
}
_WRITE: dict[int | str, dict[str, object]] = {
    403: {
        "model": ErrorResponse,
        "description": (
            "无权访问 AUTH_FORBIDDEN，来源不可信 AUTH_ORIGIN_FORBIDDEN，"
            "或 CSRF 校验失败 AUTH_CSRF_INVALID"
        ),
    }
}
_MISSING: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "医疗机构不存在"}
}


async def _read(
    request: Request, user: Annotated[Principal, Depends(require_permission(VIEW))]
) -> service.InstitutionDirectory:
    return service.directory(authentication(request), user)


async def _preview(
    request: Request, user: Annotated[Principal, Depends(require_permission(CREATE))]
) -> service.InstitutionDirectory:
    return service.directory(authentication(request), user)


def _write(code: str) -> Callable[..., Awaitable[service.InstitutionDirectory]]:
    async def check(
        request: Request,
        user: Annotated[Principal, Depends(write_principal)],
        access: Annotated[MyPermissions, Depends(my_permissions)],
    ) -> service.InstitutionDirectory:
        access.require(code)
        require_json(request)
        return service.directory(authentication(request), user)

    return check


Reader = Annotated[service.InstitutionDirectory, Depends(_read)]


def _result[T](
    request: Request, response: Response, data: T, message: str = "查询成功"
) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


@router.get(
    "/next-code",
    operation_id="preview_medical_institution_code",
    summary="预览下一个机构编码",
    description="仅供展示，不占号。正式编码以创建响应为准。",
    responses={409: {"model": ErrorResponse, "description": "机构编码已用尽"}},
)
async def preview(
    request: Request,
    response: Response,
    directory: Annotated[service.InstitutionDirectory, Depends(_preview)],
) -> Success[InstitutionCode]:
    return _result(request, response, await directory.preview())


@router.post(
    "",
    operation_id="create_medical_institution",
    status_code=201,
    summary="新增医疗机构",
    description="机构名称全局唯一。后端自动分配编码，成功时返回实际保存的详情。",
    openapi_extra=_CSRF,
    responses={**_WRITE, 409: {"model": ErrorResponse, "description": "名称重复或编码已用尽"}},
)
async def create(
    data: InstitutionCreate,
    request: Request,
    response: Response,
    directory: Annotated[service.InstitutionDirectory, Depends(_write(CREATE))],
) -> Success[InstitutionDetail]:
    return _result(request, response, await directory.create(data, recorder(request)), "新增成功")


@router.get(
    "",
    operation_id="list_medical_institutions",
    summary="分页查询医疗机构",
    description="有查看权限即可，默认含停用机构。筛选条件取交集，按 ID 降序，电话脱敏。",
)
async def list_institutions(
    request: Request,
    response: Response,
    directory: Reader,
    query: Annotated[InstitutionQuery, Query()],
) -> Success[InstitutionPage]:
    return _result(request, response, await directory.list_page(query))


@router.get(
    "/summary",
    operation_id="get_medical_institution_summary",
    summary="查询医疗机构全局统计",
    description="管理员或有查看权限者可查。统计全部机构，不接受查询参数。无机构时三项均为 0。",
)
async def summary(
    request: Request, response: Response, directory: Reader
) -> Success[InstitutionSummary]:
    if request.query_params:
        raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "机构汇总不接受查询参数")
    return _result(request, response, await directory.summary())


@router.get(
    "/{id}",
    operation_id="get_medical_institution",
    summary="查看医疗机构详情",
    description="有查看权限即可查看完整电话和备注，包括已停用机构。",
    responses=_MISSING,
)
async def detail(
    id: InstitutionId, request: Request, response: Response, directory: Reader
) -> Success[InstitutionDetail]:
    return _result(request, response, await directory.detail(int(id)))


@router.patch(
    "/{id}",
    operation_id="update_medical_institution",
    summary="编辑启用中的医疗机构",
    description="仅提交改动字段。可空字段传 null 清空，不能更改编码和状态。",
    openapi_extra=_CSRF,
    responses={
        **_WRITE,
        **_MISSING,
        409: {"model": ErrorResponse, "description": "机构已停用或名称重复"},
    },
)
async def update(
    id: InstitutionId,
    data: InstitutionUpdate,
    request: Request,
    response: Response,
    directory: Annotated[service.InstitutionDirectory, Depends(_write(UPDATE))],
) -> Success[InstitutionDetail]:
    return _result(
        request, response, await directory.change(int(id), data, recorder(request)), "修改成功"
    )


@router.patch(
    "/{id}/status",
    operation_id="set_medical_institution_status",
    summary="启用或停用医疗机构",
    description="重复设置当前状态不修改记录。停用后仍可查看详情和重新启用。",
    openapi_extra=_CSRF,
    responses={**_WRITE, **_MISSING},
)
async def set_status(
    id: InstitutionId,
    data: InstitutionStatus,
    request: Request,
    response: Response,
    directory: Annotated[service.InstitutionDirectory, Depends(_write(CHANGE_STATUS))],
) -> Success[InstitutionDetail]:
    return _result(
        request, response, await directory.change(int(id), data, recorder(request)), "状态设置成功"
    )
