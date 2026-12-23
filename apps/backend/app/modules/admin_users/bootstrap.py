"""One local Compose install. Ordinary API starts do not request an account."""

import asyncio
from pathlib import Path

from argon2 import Type, extract_parameters
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.admin_users import identity, repository
from app.modules.admin_users.model import AdminUser


def require_local(config: Settings) -> None:
    if not (
        config.app_env == "development"
        and config.mysql_host == "127.0.0.1"
        and config.mysql_port == 3306
        and config.mysql_database == "patient_replica_dev"
        and config.mysql_user == "patient_replica_app"
        and config.mysql_server_public_key
    ):
        raise RuntimeError("First admin requires the local development Compose database")


async def initialize_local_admin(
    config: Settings, sessions: async_sessionmaker[AsyncSession] | None
) -> None:
    require_local(config)
    if not config.local_admin_request or sessions is None:
        raise RuntimeError("Missing local initialization request or database")
    async with sessions.begin() as session:
        if await repository.has_accounts(session, lock=True):
            return
        encoded = await asyncio.to_thread(_consume_request, config.local_admin_request)
        await repository.add(
            session,
            AdminUser(
                username=identity.normalize_username("zyx_admin"),
                real_name=identity.normalize_real_name("系统管理员"),
                phone=identity.normalize_phone("13900000000"),
                email=None,
                password_hash=encoded,
                is_admin=True,
                created_by=None,
            ),
        )


def _consume_request(request_id: str) -> str:
    # The marker lives in this container across Uvicorn reloads and restarts.
    # It must survive a database rollback or interruption of the host launcher.
    try:
        Path(f"/tmp/first-{request_id}.used").touch(exist_ok=False)
        encoded = Path(f"/run/keys/first-{request_id}").read_text(encoding="ascii")
    except (FileExistsError, FileNotFoundError):
        raise RuntimeError(
            "Missing or spent first admin request. Confirm with init-admin."
        ) from None
    if extract_parameters(encoded).type != Type.ID:
        raise RuntimeError("Invalid local initialization request")
    return encoded
