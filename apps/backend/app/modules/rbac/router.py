from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.dependencies import authentication, principal, recorder, require_json, write_principal
from app.common.responses import ErrorResponse, Success
from app.modules.admin_users.schema import AdminId, AdminPage
from app.modules.auth.tokens import Principal
from app.modules.rbac.directory import Directory, tree
from app.modules.rbac.model import Department, Role
from app.modules.rbac.schema import (
    DepartmentCreate,
    DepartmentDetail,
    DepartmentRow,
    DirectoryEdit,
    DirectoryQuery,
    PermissionEdit,
    PermissionMenu,
    RoleCreate,
    RoleDetail,
    RoleQuery,
    RoleRow,
)

router = APIRouter(
    tags=["RBAC"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "仅管理员，写入还要求可信来源和有效 CSRF"},
        503: {"model": ErrorResponse, "description": "服务不可用，请重新查询结果"},
    },
)
_MISSING: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "部门或角色不存在"}
}
_CONFLICT: dict[int | str, dict[str, object]] = {
    409: {"model": ErrorResponse, "description": "名称重复、关联占用、版本或并发冲突"}
}
_WRITE = {**_MISSING, **_CONFLICT}
_CSRF = {
    "parameters": [
        {"name": "X-CSRF-Token", "in": "header", "required": True, "schema": {"type": "string"}}
    ]
}
_RULE = "仅管理员。名称重复或版本冲突返回 409。并发冲突、超时或结果未知时先刷新核对，禁止自动重试。"


async def read(request: Request, user: Annotated[Principal, Depends(principal)]) -> Directory:
    auth = authentication(request)
    await auth.require_admin(user)
    return Directory(auth, user, recorder(request))


async def write(
    request: Request, user: Annotated[Principal, Depends(write_principal)]
) -> Directory:
    if request.method != "DELETE":
        require_json(request)
    return Directory(authentication(request), user, recorder(request))


Reader = Annotated[Directory, Depends(read)]
Writer = Annotated[Directory, Depends(write)]


def result[T](request: Request, response: Response, data: T) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(
        code="SUCCESS", message="操作成功", data=data, request_id=request.state.request_id
    )


def _example(data: object) -> dict[int | str, dict[str, object]]:
    envelope = {"code": "SUCCESS", "message": "操作成功", "request_id": "a" * 32, "data": data}
    return {200: {"content": {"application/json": {"example": envelope}}}}


_DEPT = {
    "id": "1",
    "name": "示例部门",
    "description": "管理部门",
    "status": 1,
    "version": 1,
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-01T00:00:00Z",
}
_ROLE = {**_DEPT, "department_id": "1", "name": "示例角色", "description": "查看概况"}
_PAGE = {"page": 1, "page_size": 20, "total": 1}


@router.get(
    "/permissions/tree",
    responses=_example([menu.model_dump() for menu in tree()]),
    operation_id="get_permission_tree",
    summary="管理员读取业务权限树",
    description=(
        "依次返回一级菜单、二级业务模块和操作权限。前两级的 key 仅用于展示和批量选择。"
        "角色授权只提交操作 code，同一角色须满足 requires 中的依赖。不包含系统管理。"
    ),
)
async def permission_tree(
    request: Request, response: Response, directory: Reader
) -> Success[list[PermissionMenu]]:
    return result(request, response, tree())


@router.put(
    "/roles/{id}/permissions",
    operation_id="set_role_permissions",
    summary="全量替换角色权限",
    description=_RULE
    + "与角色编辑共享 version。空数组撤销全部，保存会清理失效项，缺前置权限返回 422。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def set_permissions(
    id: AdminId, data: PermissionEdit, request: Request, response: Response, directory: Writer
) -> Success[RoleDetail]:
    return result(request, response, await directory.grant(int(id), data))


@router.get(
    "/departments",
    operation_id="list_departments",
    responses=_example({**_PAGE, "items": [_DEPT]}),
    summary="管理员分页查询部门",
    description="按 ID 升序分页，省略状态时包含停用项。",
)
async def list_departments(
    request: Request,
    response: Response,
    directory: Reader,
    query: Annotated[DirectoryQuery, Query()],
) -> Success[AdminPage[DepartmentRow]]:
    return result(request, response, await directory.departments(query))


@router.get(
    "/departments/{id}",
    operation_id="get_department",
    summary="管理员读取部门详情",
    responses={**_MISSING, **_example({**_DEPT, "member_count": 0, "role_count": 1})},
)
async def get_department(
    id: AdminId, request: Request, response: Response, directory: Reader
) -> Success[DepartmentDetail]:
    detail = await directory.get(Department, int(id))
    assert isinstance(detail, DepartmentDetail)
    return result(request, response, detail)


@router.post(
    "/departments",
    operation_id="create_department",
    status_code=201,
    summary="创建部门",
    description=_RULE + "部门名称全局唯一，默认启用。",
    responses=_CONFLICT,
    openapi_extra=_CSRF,
)
async def create_department(
    data: DepartmentCreate, request: Request, response: Response, directory: Writer
) -> Success[DepartmentDetail]:
    detail = await directory.create(data)
    assert isinstance(detail, DepartmentDetail)
    return result(request, response, detail)


@router.patch(
    "/departments/{id}",
    operation_id="update_department",
    summary="编辑或启停部门",
    description=_RULE + "提交当前 version，实际变更加一。停用保留关联，恢复按当前关系生效。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def update_department(
    id: AdminId, data: DirectoryEdit, request: Request, response: Response, directory: Writer
) -> Success[DepartmentDetail]:
    detail = await directory.edit(Department, int(id), data)
    assert isinstance(detail, DepartmentDetail)
    return result(request, response, detail)


@router.delete(
    "/departments/{id}",
    operation_id="delete_department",
    status_code=204,
    summary="删除部门",
    description=_RULE + "提交当前 version，有角色或成员时不可删除。重复删除返回 404。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def delete_department(
    id: AdminId,
    version: Annotated[int, Query(ge=1, le=4294967295, examples=[1])],
    directory: Writer,
) -> Response:
    await directory.remove(Department, int(id), version)
    return Response(status_code=204)


@router.get(
    "/roles",
    operation_id="list_roles",
    responses=_example({**_PAGE, "items": [_ROLE]}),
    summary="管理员分页查询角色",
    description="按 ID 升序分页，省略状态时包含停用项。",
)
async def list_roles(
    request: Request, response: Response, directory: Reader, query: Annotated[RoleQuery, Query()]
) -> Success[AdminPage[RoleRow]]:
    return result(request, response, await directory.roles(query))


@router.get(
    "/roles/{id}",
    operation_id="get_role",
    summary="管理员读取角色详情",
    responses={
        **_MISSING,
        **_example({**_ROLE, "permission_codes": ["ods.view"], "invalid_permission_codes": []}),
    },
)
async def get_role(
    id: AdminId, request: Request, response: Response, directory: Reader
) -> Success[RoleDetail]:
    detail = await directory.get(Role, int(id))
    assert isinstance(detail, RoleDetail)
    return result(request, response, detail)


@router.post(
    "/roles",
    operation_id="create_role",
    status_code=201,
    summary="创建角色",
    description=_RULE + "同部门名称唯一，初始权限默认为空，须包含前置项。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def create_role(
    data: RoleCreate, request: Request, response: Response, directory: Writer
) -> Success[RoleDetail]:
    detail = await directory.create(data)
    assert isinstance(detail, RoleDetail)
    return result(request, response, detail)


@router.patch(
    "/roles/{id}",
    operation_id="update_role",
    summary="编辑或启停角色",
    description=_RULE + "提交当前 version，实际变更加一。停用保留关联，恢复按当前关系生效。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def update_role(
    id: AdminId, data: DirectoryEdit, request: Request, response: Response, directory: Writer
) -> Success[RoleDetail]:
    detail = await directory.edit(Role, int(id), data)
    assert isinstance(detail, RoleDetail)
    return result(request, response, detail)


@router.delete(
    "/roles/{id}",
    operation_id="delete_role",
    status_code=204,
    summary="删除角色",
    description=_RULE + "提交当前 version，有成员时不可删除，删除后清理权限。重复删除返回 404。",
    responses=_WRITE,
    openapi_extra=_CSRF,
)
async def delete_role(
    id: AdminId,
    version: Annotated[int, Query(ge=1, le=4294967295, examples=[1])],
    directory: Writer,
) -> Response:
    await directory.remove(Role, int(id), version)
    return Response(status_code=204)
