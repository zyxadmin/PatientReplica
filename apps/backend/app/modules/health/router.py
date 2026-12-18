from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_session_factory
from app.common.responses import ErrorResponse, Success
from app.modules.health.schema import Liveness, Readiness
from app.modules.health.service import require_database

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", operation_id="health_live", summary="服务存活检查")
async def live(request: Request) -> Success[Liveness]:
    return Success(
        code="SUCCESS",
        message="服务运行正常",
        data=Liveness(status="ok"),
        request_id=request.state.request_id,
    )


@router.get(
    "/ready",
    operation_id="health_ready",
    summary="数据库就绪检查",
    responses={503: {"model": ErrorResponse, "description": "数据库暂时不可用"}},
)
async def ready(
    request: Request,
    sessions: Annotated[async_sessionmaker[AsyncSession] | None, Depends(get_session_factory)],
) -> Success[Readiness]:
    await require_database(sessions, request.app.state.settings.db_connect_timeout)
    return Success(
        code="SUCCESS",
        message="服务已就绪",
        data=Readiness(status="ready", database="ok"),
        request_id=request.state.request_id,
    )
