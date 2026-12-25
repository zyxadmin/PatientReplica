import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI

from app.api.access import validate_routes
from app.api.dependencies import audit_body_error
from app.api.router import router
from app.common.responses import ErrorResponse
from app.core.config import Settings
from app.core.exceptions import register_handlers
from app.core.logging import configure_logging, logger
from app.core.middleware import RequestTrace
from app.core.security import generate_initial_password, hash_password
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.integrations.redis_guard import RedisGuard, open_redis
from app.modules.admin_users.bootstrap import initialize_local_admin
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import load_keys
from app.modules.literature.gateway import LiteratureGateway
from app.modules.ods.examples import add_response_examples
from app.modules.operation_logs.publisher import Publisher


class ManagementAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        previous = self.openapi_schema
        document = super().openapi()
        if document is not previous:
            add_response_examples(document)
        return document


def create_app(settings: Settings | None = None) -> FastAPI:
    # Keep schema generation independent of local secrets and running services.
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        config = settings or Settings()
        configure_logging(config)
        application.state.settings = config
        engine = create_engine(config) if config.mysql_password is not None else None
        async with AsyncExitStack() as resources:
            if engine is not None:
                resources.push_async_callback(engine.dispose)
            redis = open_redis(config)
            if redis is not None:
                resources.push_async_callback(redis.aclose)
            gateway = await asyncio.to_thread(LiteratureGateway, config)
            resources.push_async_callback(gateway.close)
            application.state.literature_gateway = gateway
            application.state.literature_redis = redis
            publisher = Publisher()
            resources.push_async_callback(publisher.close)
            application.state.operation_publisher = publisher
            application.state.redis_guard = RedisGuard(redis, config) if redis is not None else None
            application.state.render_slots = asyncio.Semaphore(4)
            application.state.sessions = session_factory(engine) if engine is not None else None
            keys = await asyncio.to_thread(load_keys, config)
            application.state.auth = None
            if keys is not None and application.state.redis_guard is not None:
                dummy = await asyncio.to_thread(hash_password, generate_initial_password())
                application.state.auth = Authentication(
                    config,
                    keys,
                    application.state.sessions,
                    application.state.redis_guard,
                    dummy,
                    asyncio.Semaphore(4),
                )
            if config.app_env == "development" and config.local_admin_request:
                await initialize_local_admin(config, application.state.sessions)
            publisher.start()
            logger.info(
                "startup", extra={"fields": {"app": config.app_name, "env": config.app_env}}
            )
            yield
        logger.info("shutdown")

    application = ManagementAPI(
        title="PatientReplica Management API",
        version="0.1.0",
        lifespan=lifespan,
        responses={
            422: {"model": ErrorResponse, "description": "参数校验失败"},
            500: {"model": ErrorResponse, "description": "服务内部错误"},
        },
    )
    application.add_middleware(RequestTrace)
    register_handlers(application, audit_body_error)
    validate_routes(router)
    application.include_router(router)
    return application


app = create_app()
