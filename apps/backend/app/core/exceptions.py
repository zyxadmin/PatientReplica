from collections.abc import Awaitable, Callable, Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.common.responses import ErrorResponse


class ApplicationError(Exception):
    """Only use public, input-independent messages at this boundary."""

    def __init__(
        self, status: int, code: str, message: str, *, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, data=None, request_id=request.state.request_id)
    response = JSONResponse(body.model_dump(), status_code=status, headers=headers)
    # Include validation and unexpected errors on sensitive routes.
    if {"authentication", "medical_institutions", "ods", "literature"}.intersection(
        getattr(request.scope.get("route"), "tags", ())
    ):
        response.headers["Cache-Control"] = "no-store"
    return response


_HTTP_ERRORS = {
    400: ("COMMON_INVALID_PARAMETER", "请求参数无效"),
    401: ("AUTH_UNAUTHORIZED", "请先登录"),
    403: ("AUTH_FORBIDDEN", "无权访问"),
    404: ("COMMON_NOT_FOUND", "资源不存在"),
    405: ("COMMON_METHOD_NOT_ALLOWED", "请求方法不允许"),
    422: ("COMMON_VALIDATION_ERROR", "参数校验失败"),
    429: ("COMMON_RATE_LIMITED", "请求过于频繁"),
    500: ("COMMON_INTERNAL_ERROR", "服务内部错误"),
}


def register_handlers(
    app: FastAPI, audit_body_error: Callable[[Request, str], Awaitable[None]]
) -> None:
    @app.exception_handler(ApplicationError)
    async def application_error(request: Request, exc: ApplicationError) -> JSONResponse:
        return error_response(request, exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        await audit_body_error(request, _HTTP_ERRORS[422][0])
        if "literature" in getattr(request.scope.get("route"), "tags", ()):
            # Neither the rejected text nor arbitrary client-supplied field names are public.
            if any(error["loc"][:2] == ("body", "keywords") for error in exc.errors()):
                return error_response(
                    request,
                    422,
                    _HTTP_ERRORS[422][0],
                    "检索词须为 1 至 20 条公开医学短语，每条最多 80 字，不能含个人信息或查询语法",
                )
        return error_response(request, 422, *_HTTP_ERRORS[422])

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code, message = _HTTP_ERRORS.get(exc.status_code, ("COMMON_HTTP_ERROR", "请求失败"))
        if exc.status_code == 400:
            await audit_body_error(request, code)
        return error_response(request, exc.status_code, code, message, exc.headers)
