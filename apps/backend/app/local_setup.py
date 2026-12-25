"""Read-only preflight and password preparation for deploy/start-local.ps1."""

import asyncio
import os
import stat
import sys
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text

from app.core.config import Settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.admin_users import repository
from app.modules.admin_users.bootstrap import require_local
from app.modules.literature import model as _literature  # noqa: F401
from app.modules.medical_institutions import model as _institutions  # noqa: F401
from app.modules.ods.model import RawFile
from app.modules.operation_logs import model as _logs  # noqa: F401
from app.modules.rbac import model as _rbac  # noqa: F401


class MissingOriginals(RuntimeError):
    """A replacement volume can be writable while containing none of the original files."""


def _check_files(root: Path, files: list[tuple[str, int]]) -> None:
    try:
        for name, size in files:
            path = root / name
            if name != path.name or path.parent != root:
                raise MissingOriginals
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size != size
                or not os.access(path, os.R_OK)
            ):
                raise MissingOriginals
    except (OSError, ValueError):
        raise MissingOriginals from None


async def database_state(config: Settings, *, check_columns: bool = False) -> str:
    require_local(config)
    engine = create_engine(config)
    try:
        async with session_factory(engine)() as session:
            connection = await session.connection()
            tables = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
            if not tables and not await connection.run_sync(lambda c: inspect(c).get_view_names()):
                return "new"
            if "alembic_version" not in tables:
                raise RuntimeError("Unknown schema. Inspect the database before continuing.")
            versions = list(await session.scalars(text("SELECT version_num FROM alembic_version")))
            scripts = ScriptDirectory.from_config(Config("alembic.ini"))
            if versions != [scripts.get_current_head()]:
                return "outdated"
            if not set(Base.metadata.tables) <= tables:
                raise RuntimeError("Incomplete schema. Inspect the database before continuing.")
            if check_columns:
                columns = await session.execute(
                    text(
                        "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE()"
                    )
                )
                available = {(table, name) for table, name in columns}
                if any(
                    (table.name, column.name) not in available
                    for table in Base.metadata.tables.values()
                    for column in table.columns
                ):
                    raise RuntimeError("Incomplete schema. Inspect the database before continuing.")
            # Local startup only. Include voided files, whose originals must also be retained.
            root = config.ods_storage_root
            if root is not None:
                if not root.is_absolute() or not await asyncio.to_thread(root.is_dir):
                    raise MissingOriginals
                rows = await session.stream(select(RawFile.file_path, RawFile.file_size))
                try:
                    async for page in rows.partitions(256):
                        await asyncio.to_thread(_check_files, root, [(n, s) for n, s in page])
                finally:
                    await rows.close()
            if not await repository.has_accounts(session):
                return "empty"
            if not await session.scalar(
                text("SELECT 1 FROM admin_users WHERE is_admin=1 AND status=1 LIMIT 1")
            ):
                raise RuntimeError("No active administrator. Inspect the database before startup.")
            return "existing"
    finally:
        await engine.dispose()


if __name__ == "__main__":
    if sys.argv[1:] == ["state"]:
        try:
            print(asyncio.run(database_state(Settings())))
        except MissingOriginals:
            sys.exit("ODS_STORAGE_UNAVAILABLE: restore the matching originals volume")
    elif sys.argv[1:] == ["hash"]:
        try:
            print(hash_password(sys.stdin.buffer.read(513).decode("utf-8")))
        except ValueError:
            sys.exit("Invalid initial password. Use 8-128 characters and at least three classes.")
    else:
        sys.exit("Expected state or hash")
