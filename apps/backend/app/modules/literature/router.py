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
from app.modules.auth.tokens import Principal
from app.modules.literature import service
from app.modules.literature.permissions import MANAGE
from app.modules.literature.schema import (
    DiseaseCreate,
    DiseaseDetail,
    DiseaseId,
    DiseasePage,
    DiseasePatch,
    DiseaseQuery,
)
from app.modules.rbac.service import MyPermissions

router = APIRouter(
    prefix="/literature-diseases",
    tags=["literature"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "无权访问或写入来源、CSRF 校验失败"},
        503: {"model": ErrorResponse, "description": "认证或病种服务不可用"},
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


async def _read(
    request: Request, user: Annotated[Principal, Depends(require_permission(MANAGE))]
) -> service.DiseaseDirectory:
    return service.directory(authentication(request), user)


async def _write(
    request: Request,
    user: Annotated[Principal, Depends(write_principal)],
    access: Annotated[MyPermissions, Depends(my_permissions)],
) -> service.DiseaseDirectory:
    access.require(MANAGE)
    require_json(request)
    return service.directory(authentication(request), user)


Writer = Annotated[service.DiseaseDirectory, Depends(_write)]


def _result[T](request: Request, response: Response, data: T, message: str) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


@router.get(
    "", operation_id="list_literature_diseases", summary="按中文名和 ID 分页查询病种，含停用项"
)
async def list_diseases(
    request: Request,
    response: Response,
    directory: Annotated[service.DiseaseDirectory, Depends(_read)],
    query: Annotated[DiseaseQuery, Query()],
) -> Success[DiseasePage]:
    return _result(request, response, await directory.list_page(query), "查询成功")


@router.post(
    "",
    operation_id="create_literature_disease",
    status_code=201,
    summary="新增病种和检索词",
    openapi_extra=_CSRF,
    responses={409: {"model": ErrorResponse, "description": "病种名称已存在"}},
)
async def create(
    data: DiseaseCreate,
    request: Request,
    response: Response,
    directory: Writer,
) -> Success[DiseaseDetail]:
    return _result(request, response, await directory.create(data, recorder(request)), "新增成功")


@router.patch(
    "/{id}",
    operation_id="update_literature_disease",
    summary="修改病种、检索词或启停状态",
    description="提交当前 version 和待修改字段。别名按语言分别替换，英文名可传 null 清空。",
    openapi_extra=_CSRF,
    responses={
        404: {"model": ErrorResponse, "description": "病种不存在"},
        409: {"model": ErrorResponse, "description": "病种名称已存在或版本冲突，请刷新后核对"},
    },
)
async def update(
    id: DiseaseId,
    data: DiseasePatch,
    request: Request,
    response: Response,
    directory: Writer,
) -> Success[DiseaseDetail]:
    result = await directory.update(int(id), data, recorder(request))
    return _result(request, response, result, "修改成功")
