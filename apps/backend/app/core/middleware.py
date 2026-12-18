import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.exceptions import error_response
from app.core.logging import logger


class RequestTrace:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        request = Request(scope)
        request.state.request_id = uuid4().hex
        status: int | None = None
        failure: str | None = None

        async def send_traced(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request.state.request_id
            await send(message)

        try:
            await self.app(scope, receive, send_traced)
        except Exception as exc:
            failure = type(exc).__name__
            if status is not None:
                raise
            response = error_response(request, 500, "COMMON_INTERNAL_ERROR", "服务内部错误")
            await response(scope, receive, send_traced)
        finally:
            route = scope.get("route")
            # Nested routers may omit the API prefix from the route template.
            # Only use the complete path when it matches a static application route.
            path = getattr(route, "path", "unmatched")
            if route is not None and not scope.get("path_params"):
                path = scope["path"]
            fields = {
                "request_id": request.state.request_id,
                "method": request.method,
                "path": path,
                "module": getattr(scope.get("endpoint"), "__module__", None),
                "operation": getattr(route, "operation_id", None),
                "status_code": status,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
                "error_type": failure,
            }
            level = logging.ERROR if failure or (status and status >= 500) else logging.INFO
            logger.log(level, "http_request", extra={"fields": fields})
