from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.dependencies import authentication, require_permission
from app.common.responses import ErrorResponse, Success
from app.modules.auth.service import unavailable
from app.modules.auth.tokens import Principal
from app.modules.literature.permissions import SEARCH
from app.modules.literature.search_query import inputs, invalid
from app.modules.literature.search_schema import (
    Conditions,
    PageConditions,
    SearchCount,
    SearchOptions,
    SearchPage,
)
from app.modules.literature.search_service import LiteratureSearch

router = APIRouter(
    tags=["literature"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "无文献检索权限"},
        503: {"model": ErrorResponse, "description": "认证、数据源、分页配置、限频或出口不可用"},
    },
)
_ERRORS: dict[int | str, dict[str, object]] = {
    409: {"model": ErrorResponse, "description": "数据源停用、配置已更新或分页凭据已失效"},
    429: {
        "model": ErrorResponse,
        "description": "请求过于频繁",
        "headers": {"Retry-After": {"schema": {"type": "integer"}}},
    },
    502: {"model": ErrorResponse, "description": "来源响应无效、过大或含明确撤稿记录"},
    504: {"model": ErrorResponse, "description": "来源请求超时"},
}
_TERMS = {
    "name": "X-Literature-Terms",
    "in": "header",
    "required": False,
    "description": "UTF-8 JSON 的无填充 base64url。temporary_terms 与病种二选一，"
    "extra_terms 可选，各为 1 到 5 个公开医学短语，每条最多 80 字。",
    "schema": {"type": "string", "maxLength": 3072},
}
_CURSOR = {
    "name": "X-Literature-Cursor",
    "in": "header",
    "required": False,
    "description": "上一页的 next_cursor，首次请求省略，15 分钟内仅供原会话及同一条件使用。",
    "schema": {"type": "string", "maxLength": 4096},
}


def _service(
    request: Request, user: Annotated[Principal, Depends(require_permission(SEARCH))]
) -> LiteratureSearch:
    sessions = authentication(request).sessions
    if sessions is None:
        raise unavailable()
    return LiteratureSearch(
        sessions, user, request.app.state.literature_gateway, request.app.state.literature_redis
    )


Reader = Annotated[LiteratureSearch, Depends(_service)]


def _result[T](request: Request, response: Response, data: T) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(
        code="SUCCESS", message="查询成功", data=data, request_id=request.state.request_id
    )


@router.get(
    "/literature-options",
    operation_id="get_literature_options",
    summary="读取可用数据源和病种检索词",
)
async def options(request: Request, response: Response, reader: Reader) -> Success[SearchOptions]:
    if request.query_params or any(
        k in request.headers for k in ("x-literature-terms", "x-literature-cursor")
    ):
        raise invalid()
    return _result(request, response, await reader.options())


@router.get(
    "/literature-counts",
    operation_id="count_literature",
    summary="查询符合条件的文献数量",
    openapi_extra={"parameters": [_TERMS]},
    responses=_ERRORS,
)
async def count(
    request: Request, response: Response, reader: Reader, filters: Annotated[Conditions, Query()]
) -> Success[SearchCount]:
    words, _ = inputs(request.headers, request.query_params, page=False)
    return _result(request, response, await reader.search(filters, words, None))


@router.get(
    "/literature-results",
    operation_id="list_literature_results",
    summary="按条件查询一页原文元数据",
    openapi_extra={"parameters": [_TERMS, _CURSOR]},
    responses=_ERRORS,
)
async def results(
    request: Request,
    response: Response,
    reader: Reader,
    filters: Annotated[PageConditions, Query()],
) -> Success[SearchPage]:
    words, token = inputs(request.headers, request.query_params, page=True)
    data = await reader.search(filters, words, token)
    return _result(request, response, cast(SearchPage, data))
