"""Administrative ODS routes. Institution options do not require file storage."""

import base64
import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Never

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.dependencies import (
    authentication,
    get_session_factory,
    my_permissions,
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
from app.modules.ods.permissions import REPROCESS, UPLOAD, VIEW, VIEW_RECORDS, VOID
from app.modules.rbac.service import MyPermissions

router = APIRouter(
    prefix="/ods",
    tags=["ods"],
    responses={
        401: {"model": ErrorResponse, "description": "请重新登录"},
        403: {"model": ErrorResponse, "description": "无权访问（AUTH_FORBIDDEN）"},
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
    403: {
        "model": ErrorResponse,
        "description": (
            "无权访问 AUTH_FORBIDDEN，来源不可信 AUTH_ORIGIN_FORBIDDEN，"
            "或 CSRF 校验失败 AUTH_CSRF_INVALID"
        ),
    },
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


@dataclass(frozen=True)
class Access:
    user: Principal
    permissions: MyPermissions


async def _read(
    response: Response,
    user: Annotated[Principal, Depends(principal)],
    permissions: Annotated[MyPermissions, Depends(my_permissions)],
) -> Access:
    permissions.require(VIEW)
    response.headers["Cache-Control"] = "no-store"
    return Access(user, permissions)


Reader = Annotated[Access, Depends(_read)]


def _raw(user: Reader) -> Access:
    user.permissions.require(VIEW_RECORDS)
    return user


def _file_reader(request: Request, user: Reader) -> Access:
    if "X-ODS-Patient-No" in request.headers:
        return _raw(user)
    return user


def _batch_reader(request: Request, user: Reader) -> Access:
    if "batch_name" in request.query_params:
        return _raw(user)
    return user


def _write(code: str) -> Callable[..., Awaitable[Access]]:
    async def check(
        response: Response,
        user: Annotated[Principal, Depends(write_principal)],
        permissions: Annotated[MyPermissions, Depends(my_permissions)],
    ) -> Access:
        permissions.require(code)
        response.headers["Cache-Control"] = "no-store"
        return Access(user, permissions)

    return check


RawReader = Annotated[Access, Depends(_raw)]
Uploader = Annotated[Access, Depends(_write(UPLOAD))]
Reprocessor = Annotated[Access, Depends(_write(REPROCESS))]
Voider = Annotated[Access, Depends(_write(VOID))]
Paging = Annotated[s.PageQuery, Query()]
PatientHeader = Annotated[
    str | None,
    Header(
        alias="X-ODS-Patient-No",
        description="提供此头需 ods.view_records。"
        "脱敏患者编号原文按 UTF-8 编码后转为无填充 Base64URL。禁止放入 URL。"
        "非空白，保留大小写、空格和前导零，精确匹配。",
    ),
]


def _patient(request: Request, user: Principal, encoded: str | None) -> service.PatientQuery | None:
    values = request.headers.getlist("X-ODS-Patient-No")
    if not values:
        return None
    invalid = ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查脱敏患者编号")
    if not encoded or len(values) != 1:
        raise invalid
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        number = raw.decode("utf-8")
    except ValueError:
        raise invalid from None
    if not number.strip() or base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != encoded:
        raise invalid
    # Separate from the public CSRF token, stable across API workers in this session.
    secret = authentication(request).keys.csrf_key
    key = hmac.digest(secret, b"ods-patient-cursor-v1:" + user.jti.encode(), "sha256")
    return service.PatientQuery(number, key)


def _not_ready() -> Never:
    raise ApplicationError(503, "ODS_NOT_READY", "原始数据管理接口暂未开放")


def _directory(request: Request, user: Access) -> service.Directory:
    root = request.app.state.settings.ods_storage_root
    if root is None:
        _not_ready()
    sessions = get_session_factory(request)
    if sessions is None:
        raise ApplicationError(503, "ODS_UNAVAILABLE", "原始数据服务暂不可用")
    return service.Directory(
        sessions,
        user.user,
        root,
        request.app.state.settings.ods_dispatch_enabled,
    )


def _success[T](request: Request, data: T, message: str = "查询成功") -> Success[T]:
    return Success(code="SUCCESS", message=message, data=data, request_id=request.state.request_id)


def _visible[T: BaseModel](request: Request, user: Access, data: T) -> Success[T]:
    if VIEW_RECORDS not in user.permissions.permissions:
        service.overview(data)
    return _success(request, data)


@router.get(
    "/institution-options",
    operation_id="list_ods_institution_options",
    summary="按用途查询机构选项",
    description="upload 要求 ods.upload，仅含启用机构。filter 要求 ods.view，含停用机构。"
    "按 ID 降序，仅返回 ID 和名称。无需配置文件存储。"
    "示例：?purpose=filter&page=1&page_size=20。",
    responses={
        200: {
            "content": {
                "application/json": {
                    "example": {
                        "code": "SUCCESS",
                        "message": "查询成功",
                        "request_id": "a" * 32,
                        "data": {
                            "items": [{"id": "1", "institution_name": "示例机构"}],
                            "total": 1,
                            "page": 1,
                            "page_size": 20,
                        },
                    }
                }
            }
        },
        503: {"model": ErrorResponse, "description": "认证或机构查询服务暂不可用"},
    },
)
async def institution_options(
    request: Request, user: Reader, query: Annotated[s.InstitutionOptionQuery, Query()]
) -> Success[s.OdsPage[s.OdsInstitutionOption]]:
    if query.purpose == "upload":
        user.permissions.require(UPLOAD)
    sessions = get_session_factory(request)
    if sessions is None:
        raise ApplicationError(503, "ODS_UNAVAILABLE", "原始数据服务暂不可用")
    return _success(request, await service.institution_options(sessions, query))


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
    description="按批次名筛选需 ods.view_records。按创建时间和 ID 降序排列。"
    "声明日期范围按相交筛选，上传时间左闭右开。",
)
async def batches(
    request: Request,
    user: Annotated[Access, Depends(_batch_reader)],
    query: Annotated[s.BatchQuery, Query()],
) -> Success[s.OdsPage[s.BatchRow]]:
    return _visible(request, user, await _directory(request, user).batches(query))


@router.post(
    "/import-batches",
    operation_id="create_ods_import_batch",
    summary="创建批次并上传 Excel",
    description=(
        "同一账号的相同幂等键和相同内容返回原受理结果。改变内容须换键。"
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
    user: Uploader,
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
    log = recorder(request)
    try:
        async with storage.stage(
            directory.root,
            request.headers["content-type"],
            request.stream(),
            request.app.state.settings.ods_max_upload_bytes,
        ) as submission:
            result = await directory.admit(submission, idempotency_key, log)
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
        # Both receipt rejections return directly after the admission rollback.
        log.failure(error.code)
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
    return _visible(request, user, await _directory(request, user).batch(batch_id))


@router.get(
    "/import-batches/{batch_id}/files",
    operation_id="list_ods_batch_files",
    summary="查询批次文件（含已作废）",
    responses=_MISSING,
)
async def files(
    request: Request, batch_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.FileRow]]:
    return _visible(request, user, await _directory(request, user).files(batch_id, query))


@router.post(
    "/import-batches/{batch_id}/void",
    operation_id="void_ods_import_batch",
    summary="作废整批有效文件",
    description="存在等待或运行中任务时整批拒绝。全部已作废时返回 409。保留原件和历史。",
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def void_batch(
    batch_id: s.OdsId, request: Request, user: Voider, body: s.OdsVoid
) -> Success[s.BatchDetail]:
    require_json(request)
    detail = await _directory(request, user).void_batch(int(batch_id), body, recorder(request))
    return _success(request, detail, "批次已作废")


@router.get(
    "/files/{file_id}",
    operation_id="get_ods_file",
    summary="查询原始文件详情",
    responses=_MISSING,
    description="提供 X-ODS-Patient-No 时返回当前文件的 patient_trace。仅统计已保存业务行，"
    "不可查工作表数量为 null。作废历史仍可查，完整性与作废状态分别判断。",
)
async def file_detail(
    request: Request,
    file_id: s.OdsId,
    user: Annotated[Access, Depends(_file_reader)],
    patient_no: PatientHeader = None,
) -> Success[s.FileDetail]:
    return _visible(
        request,
        user,
        await _directory(request, user).file(file_id, _patient(request, user.user, patient_no)),
    )


@router.get(
    "/files/{file_id}/sheets",
    operation_id="list_ods_file_sheets",
    summary="按原始序号列出工作表",
    responses=_MISSING,
)
async def sheets(
    request: Request, file_id: s.OdsId, user: Reader, query: Paging
) -> Success[s.OdsPage[s.SheetRow]]:
    return _visible(request, user, await _directory(request, user).sheets(file_id, query))


@router.get(
    "/files/{file_id}/field-dictionary",
    operation_id="get_ods_field_dictionary",
    summary="查询文件字段字典",
    description="按字典原行号排列，使用所属工作表和原始列号匹配。字典行不计入业务记录数。",
    responses=_MISSING,
)
async def dictionary(
    request: Request, file_id: s.OdsId, user: RawReader, query: Paging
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
    return _visible(request, user, await _directory(request, user).tasks(file_id, query))


@router.post(
    "/files/{file_id}/retry-failed-rows",
    operation_id="retry_ods_failed_rows",
    summary="重试未解决的失败行",
    description="无失败行或已有活跃任务时返回 409。受理后按新任务 id 查询，超时先查历史。",
    status_code=202,
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def retry_failed_rows(
    request: Request,
    file_id: s.OdsId,
    user: Reprocessor,
    expected_latest_task_id: s.OdsId | None = None,
) -> Success[s.ImportTask]:
    task = await _directory(request, user).reimport(
        int(file_id), "RETRY_FAILED_ROWS", expected_latest_task_id, recorder(request)
    )
    return _success(request, task, "失败行重试任务已受理")


@router.post(
    "/files/{file_id}/rescan",
    operation_id="rescan_ods_file",
    summary="重新扫描原件",
    description="核验已存行，保留原值。受理后按新任务 id 查询，超时先查历史。",
    status_code=202,
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def rescan_file(
    request: Request,
    file_id: s.OdsId,
    user: Reprocessor,
    expected_latest_task_id: s.OdsId | None = None,
) -> Success[s.ImportTask]:
    task = await _directory(request, user).reimport(
        int(file_id), "RESCAN", expected_latest_task_id, recorder(request)
    )
    return _success(request, task, "重扫任务已受理")


@router.post(
    "/files/{file_id}/void",
    operation_id="void_ods_file",
    summary="作废文件",
    description="等待或运行中禁止作废，重复作废返回 409。保留原件和历史，退出有效统计。",
    openapi_extra=_CSRF,
    responses={**_MISSING, **_WRITE},
)
async def void_file(
    file_id: s.OdsId, request: Request, user: Voider, body: s.OdsVoid
) -> Success[s.FileDetail]:
    require_json(request)
    detail = await _directory(request, user).void_file(int(file_id), body, recorder(request))
    return _success(request, detail, "文件已作废")


@router.get(
    "/sheets/{sheet_id}",
    operation_id="get_ods_sheet",
    summary="查看工作表及原始表头",
    responses=_MISSING,
)
async def sheet(request: Request, sheet_id: s.OdsId, user: RawReader) -> Success[s.SheetDetail]:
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
        "患者模式须同时提供 X-ODS-File-Id、X-ODS-Patient-No 和当前会话内该表的 "
        "first_cursor 或 next_cursor。首次可选列，续页保持选列。文件或数据版本变化时"
        "返回 409 ODS_CURSOR_EXPIRED，重新统计。条件不匹配返回 422，非本文件业务表返回 404。"
    ),
    responses={
        **_MISSING,
        409: {"model": ErrorResponse, "description": "ODS_CURSOR_EXPIRED，请重新查询"},
    },
)
async def records(
    request: Request,
    sheet_id: s.OdsId,
    user: RawReader,
    patient_no: PatientHeader = None,
    file_id: Annotated[
        s.OdsId | None, Header(alias="X-ODS-File-Id", description="患者模式下当前文件 ID")
    ] = None,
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
    patient = _patient(request, user.user, patient_no)
    # FastAPI binds only the last scalar value. An earlier patient cursor must not be lost.
    cursors = request.query_params.getlist("cursor")
    if patient or "X-ODS-File-Id" in request.headers or any(c.startswith("pt1.") for c in cursors):
        if (
            not patient
            or not file_id
            or not cursor
            or len(request.headers.getlist("X-ODS-File-Id")) != 1
            or len(cursors) != 1
        ):
            raise ApplicationError(422, "COMMON_VALIDATION_ERROR", "请检查患者查询条件和游标")
    return _success(
        request,
        await _directory(request, user).records(
            sheet_id, limit, cursor, start_row, column_nos, patient, file_id
        ),
    )


@router.get(
    "/import-tasks/{task_id}",
    operation_id="get_ods_import_task",
    summary="查询任务进度",
    description="等待或处理时可轮询，未知总量时仅展示已处理数，不推测百分比。",
    responses=_MISSING,
)
async def task(request: Request, task_id: s.OdsId, user: Reader) -> Success[s.ImportTask]:
    return _visible(request, user, await _directory(request, user).task(task_id))


@router.get(
    "/import-errors", operation_id="list_ods_import_errors", summary="筛选导入异常与质量提示"
)
async def issues(
    request: Request, user: Reader, query: Annotated[s.ImportErrorQuery, Query()]
) -> Success[s.OdsPage[s.ImportIssue]]:
    return _visible(request, user, await _directory(request, user).issues(query))


@router.get(
    "/import-errors/{error_id}",
    operation_id="get_ods_import_error",
    summary="查看异常位置和解决情况",
    responses=_MISSING,
)
async def issue(request: Request, error_id: s.OdsId, user: Reader) -> Success[s.IssueDetail]:
    return _visible(request, user, await _directory(request, user).issue(error_id))
