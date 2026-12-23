import asyncio
import shutil
import sys
from pathlib import Path
from subprocess import check_output

import pytest
from sqlalchemy import text

from app.db.mysql import create_engine
from app.db.session import session_factory

BACKEND = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.mysql


@pytest.mark.asyncio
async def test_isolated_sessions_commit_and_rollback(mysql):
    engine = create_engine(mysql.settings)
    sessions = session_factory(engine)
    try:
        async with sessions() as first, sessions() as second:
            assert await first.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
            assert await first.scalar(text("SELECT CONNECTION_ID()")) != await second.scalar(
                text("SELECT CONNECTION_ID()")
            )
            version = await first.scalar(text("SELECT VERSION()"))
            assert version.startswith("8.4.")
            print(f"Local container {mysql.container_id[:12]} MySQL {version}")
        async with sessions.begin() as session:
            await session.execute(text("CREATE TABLE tx_probe (n INT PRIMARY KEY) ENGINE=InnoDB"))
            await session.execute(text("INSERT INTO tx_probe VALUES (1)"))
        with pytest.raises(RuntimeError, match="rollback"):
            async with sessions.begin() as session:
                await session.execute(text("INSERT INTO tx_probe VALUES (2)"))
                raise RuntimeError("rollback")
        async with sessions.begin() as session:
            assert (await session.scalars(text("SELECT n FROM tx_probe"))).all() == [1]
            await session.execute(text("DROP TABLE tx_probe"))
    finally:
        await engine.dispose()


def test_alembic_upgrade_downgrade(mysql, tmp_path):
    # Exercise the actual template in a private copy. Never edit the project's history.
    shutil.copy(BACKEND / "alembic.ini", tmp_path)
    migrations = tmp_path / "migrations"
    shutil.copytree(BACKEND / "migrations", migrations)
    shutil.copytree(BACKEND / "app", tmp_path / "app", ignore=shutil.ignore_patterns("__pycache__"))

    async def tables():
        engine = create_engine(mysql.settings)
        try:
            async with engine.connect() as connection:
                return set(await connection.scalars(text("SHOW TABLES")))
        finally:
            await engine.dispose()

    def alembic(*args):
        return check_output(
            [sys.executable, "-m", "alembic", *args], cwd=tmp_path, text=True, timeout=30
        )

    alembic("upgrade", "head")
    assert "admin_users" in asyncio.run(tables())
    alembic("check")
    assert "migration_probe" not in asyncio.run(tables())
    alembic("revision", "--rev-id", "aa01", "-m", "isolated probe")
    script = next((migrations / "versions").glob("aa01_*.py"))
    source = script.read_text(encoding="utf-8")
    source = source.replace(
        "    pass", '    op.create_table("migration_probe", sa.Column("n", sa.Integer()))', 1
    ).replace("    pass", '    op.drop_table("migration_probe")', 1)
    script.write_text(source, encoding="utf-8")
    # Only the temporary revision can be rendered offline after the online RBAC preflight.
    assert "CREATE TABLE migration_probe" in alembic("upgrade", "20261222_02:head", "--sql")
    alembic("upgrade", "head")
    assert "aa01" in alembic("current")
    assert "migration_probe" in asyncio.run(tables())
    alembic("downgrade", "-1")
    assert "aa01" not in alembic("current")
    assert "migration_probe" not in asyncio.run(tables())
    assert "admin_users" in asyncio.run(tables())
