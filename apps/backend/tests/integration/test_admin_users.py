"""Formal migrations and account invariants on a dedicated disposable MySQL instance."""

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.security import verify_password
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.admin_users.repository import get_by_username

BACKEND = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.mysql
INSERT = text("""
    INSERT INTO admin_users
        (username, real_name, phone, email, password_hash, created_by,
         created_at, updated_at, password_updated_at)
    VALUES
        (:username, '示例', :phone, :email, :encoded, :creator,
         UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6))
""")


def sample_password(number):
    return f"Example-{number}-Only!"


def account(number, creator=None):
    # Independent password vectors for distinct synthetic accounts.
    encoded = Argon2id(
        salt=f"fixture-{number:08d}".encode(), length=32, iterations=2, lanes=1, memory_cost=19456
    ).derive_phc_encoded(sample_password(number).encode())
    return {
        "username": f"example_{number}",
        "phone": f"139{number:08d}",
        "email": f"user{number}@example.org",
        "creator": creator,
        "encoded": encoded,
    }


def test_formal_migration_and_accounts(mysql, tmp_path):
    # Never read the developer's .env or write the working copy's migration history.
    shutil.copy(BACKEND / "alembic.ini", tmp_path)
    for folder in ("app", "migrations"):
        shutil.copytree(
            BACKEND / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__")
        )

    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=tmp_path, check=True, timeout=45
        )

    async def account_count():
        engine = create_engine(mysql.settings)
        try:
            async with engine.connect() as conn:
                assert await conn.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
                if not await conn.run_sync(lambda c: inspect(c).has_table("admin_users")):
                    return None
                return await conn.scalar(text("SELECT COUNT(*) FROM admin_users"))
        finally:
            await engine.dispose()

    assert asyncio.run(account_count()) is None
    migrate("upgrade", "head")
    assert asyncio.run(account_count()) == 0, "Formal upgrade must create empty admin_users"
    migrate("check")
    assert asyncio.run(account_count()) == 0
    migrate("downgrade", "base")
    assert asyncio.run(account_count()) is None
    migrate("upgrade", "head")
    migrate("check")
    asyncio.run(check_accounts(mysql.settings))


def check_schema(connection):
    schema = inspect(connection)
    columns = {col["name"]: col for col in schema.get_columns("admin_users")}
    assert set(columns) == {
        "id",
        "username",
        "real_name",
        "phone",
        "email",
        "password_hash",
        "password_version",
        "status",
        "is_admin",
        "version",
        "must_change_password",
        "created_by",
        "created_at",
        "updated_at",
        "password_updated_at",
    }
    assert {key for key, col in columns.items() if col["nullable"]} == {"created_by", "email"}
    assert schema.get_pk_constraint("admin_users")["constrained_columns"] == ["id"]
    assert columns["id"]["autoincrement"]
    assert columns["password_version"]["type"].unsigned
    assert columns["version"]["type"].unsigned
    assert any(
        index["column_names"] == ["is_admin", "status", "id"]
        for index in schema.get_indexes("admin_users")
    )
    for field, length in {
        "username": 50,
        "real_name": 50,
        "phone": 11,
        "email": 254,
        "password_hash": 255,
    }.items():
        assert columns[field]["type"].length == length
    for field in ("created_at", "updated_at", "password_updated_at"):
        assert columns[field]["type"].fsp == 6
    unique = {
        i["name"]: i["column_names"] for i in schema.get_indexes("admin_users") if i["unique"]
    }
    assert unique == {f"uq_admin_users_{key}": [key] for key in ("username", "phone", "email")}
    assert any(
        fk["constrained_columns"] == ["created_by"]
        and fk["referred_table"] == "admin_users"
        and fk["referred_columns"] == ["id"]
        for fk in schema.get_foreign_keys("admin_users")
    )
    collations = dict(
        connection.execute(
            text("""
        SELECT COLUMN_NAME, COLLATION_NAME FROM information_schema.COLUMNS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'admin_users'
           AND COLUMN_NAME IN ('username','phone','email')
    """)
        ).all()
    )
    assert set(collations) == {"username", "phone", "email"}
    for collation in collations.values():
        assert collation.startswith("utf8mb4_") and collation.endswith("_bin")


async def check_accounts(settings):
    engine = create_engine(settings)
    sessions = session_factory(engine)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(check_schema)
        async with sessions.begin() as session:
            await session.execute(INSERT, account(1) | {"email": None})
            creator = await session.scalar(
                text("SELECT id FROM admin_users WHERE username='example_1'")
            )
            assert creator is not None
            await session.execute(INSERT, account(2, creator) | {"email": None})
            await session.execute(INSERT, account(3, creator))
        async with sessions() as session:
            rows = (
                await session.execute(
                    text("""
                SELECT email, created_by, status, must_change_password, password_version
                FROM admin_users ORDER BY id
            """)
                )
            ).all()
            assert rows == [
                (None, None, 1, 0, 1),
                (None, creator, 1, 0, 1),
                (account(3)["email"], creator, 1, 0, 1),
            ]

        with pytest.raises(IntegrityError) as invalid:
            async with sessions.begin() as session:
                await session.execute(INSERT, account(4, creator + 10000))
        assert invalid.value.orig.args[0] == 1452
        with pytest.raises(IntegrityError) as protected:
            async with sessions.begin() as session:
                await session.execute(text("DELETE FROM admin_users WHERE id=:id"), {"id": creator})
        assert protected.value.orig.args[0] == 1451

        for index, field in enumerate(("username", "phone", "email"), start=1):
            await race_unique_field(sessions, creator, index, field)

        async with sessions() as session:
            assert await session.scalar(text("SELECT COUNT(*) FROM admin_users")) == 6
            for number, other in ((2, 3), (3, 2)):
                found = await get_by_username(session, f"  EXAMPLE_{number} ")
                assert found is not None and found.username == f"example_{number}"
                assert found.created_by == creator
                assert found.password_version == 1 and found.status == 1
                assert verify_password(sample_password(number), found.password_hash) is True
                assert verify_password(sample_password(other), found.password_hash) is False
            assert await get_by_username(session, account(3)["phone"]) is None
            assert await get_by_username(session, account(3)["email"]) is None
            assert await get_by_username(session, "absent_user") is None
    finally:
        await engine.dispose()


async def race_unique_field(sessions, creator, index, field):
    first = account(index * 10, creator)
    second = account(index * 10 + 1, creator) | {field: first[field]}
    ready = asyncio.Barrier(2)
    connections = set()

    async def attempt(row):
        try:
            async with sessions.begin() as session:
                connections.add(await session.scalar(text("SELECT CONNECTION_ID()")))
                await asyncio.wait_for(ready.wait(), timeout=10)
                await session.execute(INSERT, row)
            return "created"
        except IntegrityError as error:
            assert error.orig.args[0] == 1062
            assert f"uq_admin_users_{field}" in str(error.orig)
            return "duplicate"

    outcomes = await asyncio.gather(attempt(first), attempt(second), return_exceptions=True)
    assert len(connections) == 2
    assert outcomes.count("created") == outcomes.count("duplicate") == 1, outcomes
    async with sessions() as session:
        count = await session.scalar(
            text(f"SELECT COUNT(*) FROM admin_users WHERE {field}=:value"), {"value": first[field]}
        )
        assert count == 1
