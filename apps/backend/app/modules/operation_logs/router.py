from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.dependencies import authentication, principal
from app.common.responses import ErrorResponse, Success
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.schema import (
    LogDetail,
    LogFilters,
    LogId,
    LogPage,
    LogQuery,
    LogSummary,
    OperationDefinition,
)
from app.modules.operation_logs.service import History, open_history

router = APIRouter(
    prefix="/operation-logs",
    tags=["operation_logs", "authentication"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "无权访问（AUTH_FORBIDDEN）"},
        503: {"model": ErrorResponse, "description": "服务暂不可用"},
    },
)


async def _history(request: Request, user: Annotated[Principal, Depends(principal)]) -> History:
    return await open_history(authentication(request), user)


Reader = Annotated[History, Depends(_history)]


def _result[T](request: Request, response: Response, data: T) -> Success[T]:
    response.headers["Cache-Control"] = "no-store"
    return Success(
        code="SUCCESS", message="查询成功", data=data, request_id=request.state.request_id
    )


@router.get(
    "",
    operation_id="list_operation_logs",
    summary="分页查询管理员操作日志",
    description="有效管理员可查全部记录。筛选取交集，按发生时间和 ID 倒序。翻页沿用 snapshot_id。",
)
async def page(
    request: Request, response: Response, history: Reader, query: Annotated[LogQuery, Query()]
) -> Success[LogPage]:
    return _result(request, response, await history.page(query))


@router.get(
    "/definitions", operation_id="list_operation_log_definitions", summary="查询日志模块和操作定义"
)
async def definitions(
    request: Request, response: Response, history: Reader
) -> Success[list[OperationDefinition]]:
    return _result(request, response, history.definitions())


@router.get(
    "/summary",
    operation_id="get_operation_log_summary",
    summary="查询管理员操作日志汇总",
    description=(
        "与列表共用权限和筛选，统计全部匹配记录，不接受分页参数。"
        "先查汇总或列表，将返回的 snapshot_id 原样传给另一接口并保持筛选相同。"
        "空结果直接展示空态。刷新或改变筛选时省略 snapshot_id。"
    ),
)
async def summary(
    request: Request, response: Response, history: Reader, query: Annotated[LogFilters, Query()]
) -> Success[LogSummary]:
    return _result(request, response, await history.summary(query))


@router.get(
    "/{id}",
    operation_id="get_operation_log",
    summary="查看操作日志详情",
    responses={404: {"model": ErrorResponse, "description": "日志不存在或不可见"}},
)
async def detail(
    id: LogId, request: Request, response: Response, history: Reader
) -> Success[LogDetail]:
    return _result(request, response, await history.detail(int(id)))
