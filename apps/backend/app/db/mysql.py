from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import DatabaseSettings


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    # A local test server may have only a self-signed certificate. Pin its RSA
    # public key out of band instead of fetching one on an unverified connection.
    auth: dict[str, object] = {"ssl": True}
    if settings.mysql_server_public_key is not None:
        auth = {"server_public_key": settings.mysql_server_public_key.encode("ascii")}
    return create_async_engine(
        settings.database_url(),
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_connect_timeout,
        connect_args={
            **auth,
            "connect_timeout": settings.db_connect_timeout,
            "read_timeout": settings.db_connect_timeout,
        },
        hide_parameters=True,
    )
