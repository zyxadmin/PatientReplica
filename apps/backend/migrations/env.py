"""Explicit migration entry point. The HTTP service never invokes this module."""

import asyncio

from alembic import context
from sqlalchemy import Connection

from app.core.config import Settings
from app.db.base import Base
from app.db.mysql import create_engine
from app.modules.admin_users import model as _admin_users  # noqa: F401
from app.modules.literature import model as _literature  # noqa: F401
from app.modules.medical_institutions import model as _medical_institutions  # noqa: F401
from app.modules.ods import model as _ods  # noqa: F401
from app.modules.operation_logs import model as _operation_logs  # noqa: F401
from app.modules.rbac import model as _rbac  # noqa: F401
from migrations.rbac_20261222 import preflight_upgrade

target_metadata = Base.metadata


def migrate(connection: Connection | None = None) -> None:
    if connection is None:
        context.configure(dialect_name="mysql", literal_binds=True, target_metadata=target_metadata)
    else:
        context.configure(connection=connection, target_metadata=target_metadata)
        with connection.begin():
            preflight_upgrade(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    settings = Settings()
    # On Docker Desktop a single DDL statement can outlast the API's read timeout.
    if (
        settings.app_env == "development"
        and settings.mysql_host == "127.0.0.1"
        and "db_connect_timeout" not in settings.model_fields_set
    ):
        settings.db_connect_timeout = 60
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate()
else:
    asyncio.run(run_online())
