"""Run separately so a collision never shares the normal upgrade's module-scoped DB."""

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.mysql import create_engine

BACKEND = Path(__file__).resolve().parents[2]


@pytest.mark.mysql
def test_existing_admin_users_blocks_upgrade_without_data_loss(mysql, tmp_path):
    shutil.copy(BACKEND / "alembic.ini", tmp_path)
    for folder in ("app", "migrations"):
        shutil.copytree(
            BACKEND / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__")
        )

    async def snapshot(*, seed=False):
        engine = create_engine(mysql.settings)
        try:
            async with engine.begin() as conn:
                assert await conn.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
                if seed:
                    await conn.execute(text("CREATE TABLE admin_users (marker INT PRIMARY KEY)"))
                    await conn.execute(text("INSERT INTO admin_users (marker) VALUES (73)"))
                ddl = (await conn.execute(text("SHOW CREATE TABLE admin_users"))).one()[1]
                markers = (await conn.scalars(text("SELECT marker FROM admin_users"))).all()
                tables = set(await conn.scalars(text("SHOW TABLES")))
                versions = []
                if "alembic_version" in tables:
                    versions = (
                        await conn.scalars(text("SELECT version_num FROM alembic_version"))
                    ).all()
                return ddl, markers, versions
        finally:
            await engine.dispose()

    before = asyncio.run(snapshot(seed=True))
    assert before[1:] == ([73], [])
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=tmp_path,
        timeout=45,
        capture_output=True,
    )
    after = asyncio.run(snapshot())
    assert after == before, "Conflicting table, seed row and migration revision must be preserved"
    assert result.returncode != 0, "Alembic must refuse a pre-existing admin_users table"
    diagnostic = (result.stdout + result.stderr).lower()
    assert b"admin_users" in diagnostic and (
        b"1050" in diagnostic or b"already exists" in diagnostic
    )
