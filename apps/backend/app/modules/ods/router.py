"""Contract-first ODS routes. Replace each _not_ready call only with its verified use case."""

from typing import Annotated, Never

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from app.api.dependencies import (
    authentication,
    get_session_factory,
    principal,
    recorder,
    require_json,
    write_principal,
)
from app.common.responses import ErrorResponse, Success
from app.core.exceptions import ApplicationError
from app.modules.auth.tokens import Principal
from app.modules.ods import schema as s
from app.modules.ods import service, storage

router = APIRouter(
    prefix="/ods",
    tags=["ods"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        503: {
            "model": ErrorResponse,
            "description": "操作未开放或存储未配置（ODS_NOT_READY），或依赖服务暂不可用",
        },
    },
)
_MISSING: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": "资源不存在"},
}
_WRITE: dict[int | str, dict[str, object]] = {
    403: {"model": ErrorResponse, "description": "请求来源或 CSRF 校验失败"},
    409: {
        "model": ErrorResponse,
        "description": "文件已作废、任务正在等待或执行、状态不允许此操作",
    },
}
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


async def _account(request: Request, response: Response, user: Principal) -> Principal:
    await authentication(request).require_account(user)
    response.headers["Cache-Control"] = "no-store"
    return user


async def _read(
    request: Request, response: Response, user: Annotated[Principal, Depends(principal)]
) -> Principal:
    return await _account(request, response, user)


async def _write(
    request: Request, response: Response, user: Annotated[Principal, Depends(write_principal)]
) -> Principal:
    return await _account(request, response, user)


Reader = Annotated[Principal, Depends(_read)]
Writer = Annotated[Principal, Depends(_write)]
Paging = Annotated[s.PageQuery, Query()]


def _not_ready() -> Never:
    raise ApplicationError(503, "ODS_NOT_READY", "原始数据管理接口暂未开放")


def _directory(request: Request, user: Principal) -> service.Directory:
    root = request.app.state.settings.ods_storage_root
    if root is None:
        _not_ready()
    sessions = get_session_factory(request)
    if sessions is None:
        raise ApplicationError(503, "ODS_UNAVAILABLE", "原始数据服务暂不可用")
    return service.Directory(sessions, user, root, request.app.state.settings.ods_dispatch_enabled)


def _success[T](request: Request, data: T, message: str = "查询成功") -> Success[T]:
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


@router.get(
    "/summary",
    operation_id="get_ods_summary",
    summary="查询原始数据概览",
    description="仅统计有效文件，字典行不计入业务行数。",
)
async def summary(request: Request, user: Reader) -> Success[s.OdsSummary]:
    return _success(request, await _directory(request, user).summary())


@router.get(
    "/import-batches",
    operation_id="list_ods_import_batches",
    summary="筛选导入批次",
    description="按创建时间和 ID 降序排列。声明日期范围按相交筛选，上传时间左闭右开。",
)
async def batches(
    request: Request, user: Reader, query: Annotated[s.BatchQuery, Query()]
) -> Success[s.OdsPage[s.BatchRow]]:
    return _success(request, await _directory(request, user).batches(query))


@router.post(
    "/import-batches",
    operation_id="create_ods_import_batch",
    summary="创建批次并上传 Excel",
    description=(
        "同一管理员的相同幂等键和相同内容返回原受理结果。改变内容须换键。"
        "机构须启用，声明起日不得晚于止日。按机构和 SHA-256 对未作废原件查重。"
        "至少一份受理返回 202，按 task_id 查询导入进度。全部重复返回 409，"
        "无受理且包含无效文件返回 422。未配置存储时不受理，不读取或保存上传内容。"
    ),
    status_code=202,
    response_model=Success[s.UploadReceipt],
    openapi_extra={
        **_CSRF,
        "requestBody": {
            "required": True,
            "content": {"multipart/form-data": {"schema": s.UploadForm.model_json_schema()}},
        },
    },
    responses={
        **_WRITE,
        202: {
            "description": "已受理，尚未完成导入",
        },
        409: {
            "model": s.UploadConflict,
            "description": "全部重复、机构停用或幂等键冲突",
        },
        413: {"model": ErrorResponse, "description": "上传内容超过当前服务限制"},
        422: {
            "model": s.UploadInvalid,
            "description": "参数错误或无受理且包含无效文件",
        },
    },
)
async def upload(
    request: Request,
    user: Writer,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=64,
            pattern=r"^[!-~]+$",
            description="同一次上传重试时复用",
        ),
    ],
) -> Success[s.UploadReceipt] | Response:
    # Parse only after the account, origin and CSRF checks have passed.
    if (
        len(request.headers.getlist("idempotency-key")) != 1
        or len(request.headers.getlist("content-type")) != 1
        or request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "multipart/form-data"
    ):
        raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查上传类型和幂等键")
    directory = _directory(request, user)
    try:
        async with storage.stage(
            directory.root,
            request.headers["content-type"],
            request.stream(),
            request.app.state.settings.ods_max_upload_bytes,
        ) as submission:
            result = await directory.admit(submission, idempotency_key, recorder(request))
    except service.NoAcceptance as failure:
        duplicate = [f for f in failure.items if isinstance(f, s.DuplicateFile)]
        error: s.UploadConflict | s.UploadInvalid
        if len(duplicate) == len(failure.items):
            status = 409
            error = s.UploadConflict(
                code="ODS_FILE_DUPLICATE",
                message="文件均已存在",
                request_id=request.state.request_id,
                data=None,
                files=duplicate,
            )
        else:
            status = 422
            error = s.UploadInvalid(
                code="ODS_INVALID_FILE",
                message="未受理文件，请核对逐项结果",
                request_id=request.state.request_id,
                data=None,
                files=failure.items,
            )
        return JSONResponse(
            error.model_dump(mode="json"), status_code=status, headers={"Cache-Control": "no-store"}
        )
    except OSError:
        raise storage.unavailable() from None
    return _success(request, result, "批次已受理")


@router.get(
    "/import-batches/{batch_id}",
    operation_id="get_ods_import_batch",
    summary="查询批次详情",
    responses=_MISSING,
)
async def batch(request: Request, batch_id: s.OdsId, user: Reader) -> Success[s.BatchDetail]:
    return _success(request, await _directory(request, user).batch(batch_id))


@router.get(
    "/import-batches/{batch_id}/files",
    operation_id="list_ods_batch_files",
    summary="查询批次文件（含已作废）",
    responses=_MISSING,
)
async def files(
    request: Request, batch_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.FileRow]]:
    return _success(request, await _directory(request, user).files(batch_id, query))


@router.post(
    "/import-batches/{batch_id}/void",
    operation_id="void_ods_import_batch",
    summary="作废整批有效文件",
    description="存在等待或运行中任务时整批拒绝。全部已作废时返回 409。保留原件和历史。",
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def void_batch(
    batch_id: s.OdsId, request: Request, user: Writer, body: s.OdsVoid
) -> Success[s.BatchDetail]:
    require_json(request)
    _not_ready()


@router.get(
    "/files/{file_id}", operation_id="get_ods_file", summary="查询原始文件详情", responses=_MISSING
)
async def file_detail(request: Request, file_id: s.OdsId, user: Reader) -> Success[s.FileDetail]:
    return _success(request, await _directory(request, user).file(file_id))


@router.get(
    "/files/{file_id}/sheets",
    operation_id="list_ods_file_sheets",
    summary="按原始序号列出工作表",
    responses=_MISSING,
)
async def sheets(
    request: Request, file_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.SheetRow]]:
    return _success(request, await _directory(request, user).sheets(file_id, query))


@router.get(
    "/files/{file_id}/field-dictionary",
    operation_id="get_ods_field_dictionary",
    summary="查询文件字段字典",
    description="按字典原行号排列，使用所属工作表和原始列号匹配。字典行不计入业务记录数。",
    responses=_MISSING,
)
async def dictionary(
    request: Request, file_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.DictionaryEntry]]:
    return _success(request, await _directory(request, user).dictionary(file_id, query))


@router.get(
    "/files/{file_id}/tasks",
    operation_id="list_ods_import_tasks",
    summary="查看文件任务历史",
    responses=_MISSING,
)
async def tasks(
    request: Request, file_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.ImportTask]]:
    return _success(request, await _directory(request, user).tasks(file_id, query))


@router.post(
    "/files/{file_id}/retry-failed-rows",
    operation_id="retry_ods_failed_rows",
    summary="重试未解决的失败行",
    description="无失败行或已有活跃任务时返回 409。受理后按新任务 id 查询，超时先查历史。",
    status_code=202,
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def retry_failed_rows(file_id: s.OdsId, user: Writer) -> Success[s.ImportTask]:
    _not_ready()


@router.post(
    "/files/{file_id}/rescan",
    operation_id="rescan_ods_file",
    summary="重新扫描原件",
    description="核验已存行，保留原值。受理后按新任务 id 查询，超时先查历史。",
    status_code=202,
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def rescan_file(file_id: s.OdsId, user: Writer) -> Success[s.ImportTask]:
    _not_ready()


@router.post(
    "/files/{file_id}/void",
    operation_id="void_ods_file",
    summary="作废文件",
    description="等待或运行中禁止作废，重复作废返回 409。保留原件和历史，退出有效统计。",
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def void_file(
    file_id: s.OdsId, request: Request, user: Writer, body: s.OdsVoid
) -> Success[s.FileDetail]:
    require_json(request)
    _not_ready()


@router.get(
    "/sheets/{sheet_id}",
    operation_id="get_ods_sheet",
    summary="查看工作表及原始表头",
    responses=_MISSING,
)
async def sheet(request: Request, sheet_id: s.OdsId, user: Reader) -> Success[s.SheetDetail]:
    return _success(request, await _directory(request, user).sheet(sheet_id))


@router.get(
    "/sheets/{sheet_id}/records",
    operation_id="list_ods_raw_records",
    summary="按 Excel 行号浏览原始记录",
    description=(
        "按原行号升序。起始行含本行，不能与游标同时指定。游标绑定工作表、选列和数据版本，"
        "条件改变时重新开始，数据变更导致游标失效时返回 409。next_cursor 为空表示结束。"
        "不选列时返回所有列。选列按原列号升序返回 columns 和 raw_data，"
        "表头与合并区域始终使用完整原表坐标。"
    ),
    responses={
        **_MISSING,
        409: {"model": ErrorResponse, "description": "ODS_CURSOR_EXPIRED，请重新查询"},
    },
)
async def records(
    request: Request,
    sheet_id: s.OdsId,
    user: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(min_length=1)] = None,
    start_row: Annotated[s.Position | None, Query(description="Excel 原始行号，从 1 开始")] = None,
    column_nos: Annotated[
        list[s.Position] | None,
        Query(
            description="重复参数，例如 column_nos=3&column_nos=1。列号不可重复。",
            openapi_examples={"projection": {"value": [3, 1]}},
        ),
    ] = None,
) -> Success[s.RecordPage]:
    if (cursor is not None and start_row is not None) or (
        column_nos and len(column_nos) != len(set(column_nos))
    ):
        raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查游标、起始行和列号")
    return _success(
        request,
        await _directory(request, user).records(sheet_id, limit, cursor, start_row, column_nos),
    )


@router.get(
    "/import-tasks/{task_id}",
    operation_id="get_ods_import_task",
    summary="查询任务进度",
    description="等待或处理时可轮询，未知总量时仅展示已处理数，不推测百分比。",
    responses=_MISSING,
)
async def task(request: Request, task_id: s.OdsId, user: Reader) -> Success[s.ImportTask]:
    return _success(request, await _directory(request, user).task(task_id))


@router.get(
    "/import-errors", operation_id="list_ods_import_errors", summary="筛选导入异常与质量提示"
)
async def issues(
    request: Request, user: Reader, query: Annotated[s.ImportErrorQuery, Query()]
) -> Success[s.OdsPage[s.ImportIssue]]:
    return _success(request, await _directory(request, user).issues(query))


@router.get(
    "/import-errors/{error_id}",
    operation_id="get_ods_import_error",
    summary="查看异常位置和解决情况",
    responses=_MISSING,
)
async def issue(request: Request, error_id: s.OdsId, user: Reader) -> Success[s.IssueDetail]:
    return _success(request, await _directory(request, user).issue(error_id))
