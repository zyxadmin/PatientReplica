"""S1 contract. Run from apps/backend with --mysql, never against a configured database."""

import asyncio
import os
import re
from argparse import Namespace
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import IntegrityError

from app import local_setup
from app.core.config import Settings
from app.db.base import Base
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.admin_users import bootstrap

OLD = "20261221_01"
TABLES = {"departments", "roles", "user_departments", "user_roles", "role_permissions"}
INI = str(Path(__file__).resolve().parents[3] / "alembic.ini")
# Force a clean server per case only when using the original cold-container fixture.
pytestmark = [pytest.mark.mysql]
if os.getenv("PR_RBAC_MYSQL") != "1":
    pytestmark.extend(
        [
            pytest.mark.usefixtures("database"),
            pytest.mark.parametrize("database", [None], indirect=True, scope="function"),
        ]
    )


def upgrade(target="head", admin=None):
    options = Namespace(x=[] if admin is None else [f"rbac_admin_id={admin}"])
    command.upgrade(Config(INI, cmd_opts=options), target)


def sql(settings, *statements):
    async def execute():
        engine = create_engine(settings)
        try:
            async with engine.begin() as db:
                result = None
                for statement in statements:
                    result = await db.execute(text(statement))
                return result.all() if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(execute())


@pytest.fixture
def isolated(rbac_database, monkeypatch):
    # The Alembic env reads Settings(), so verify its effective endpoint before any migration.
    expected = rbac_database
    for field, value in expected.model_dump().items():
        if field.startswith(("mysql_", "db_")) or field in {"app_env", "app_name", "log_level"}:
            if field == "mysql_password":
                value = value.get_secret_value()
            monkeypatch.setenv(field.upper(), str(value))
    monkeypatch.setenv("DB_CONNECT_TIMEOUT", "30")
    config = Settings()
    assert config.app_env == "test"
    assert config.mysql_host == expected.mysql_host == "127.0.0.1"
    assert config.mysql_port == expected.mysql_port != 3306
    assert config.mysql_user == config.mysql_database == expected.mysql_database
    assert config.mysql_user.startswith(("test_", "rbactest"))
    assert config.mysql_server_public_key == expected.mysql_server_public_key
    assert sql(config, "SELECT DATABASE(), LEFT(VERSION(),3)") == [(config.mysql_database, "8.4")]
    assert sql(config, "SHOW TABLES") == []
    return config


def account(uid, status=1, creator="NULL"):
    return f"""INSERT INTO admin_users
        (id,username,real_name,phone,email,password_hash,password_version,status,
         must_change_password,created_by,created_at,updated_at,password_updated_at)
        VALUES ({uid},'sample_{uid}','Demo','139000000{uid}','u{uid}@example.test',
        'fixture-hash-{uid}',7,{status},1,{creator},NOW(6),NOW(6),NOW(6))"""


def legacy(config):
    upgrade(OLD)
    sql(
        config,
        account(11),
        account(22, creator=11),
        account(33, status=0, creator=11),
        """INSERT INTO operation_logs
        (event_id,operator_id,operator_name,ip_address,action,success,request_id,created_at)
        VALUES (UUID(),11,'Demo','127.0.0.1','auth.login',1,REPEAT('a',32),NOW(6))""",
        """INSERT INTO medical_institution(id,institution_code,institution_name,institution_type)
        VALUES (1,'MI000001','Demo',1)""",
        """INSERT INTO raw_import_batch
        (institution_id,batch_no,created_by,key_hash,request_hash,receipt)
        VALUES (1,'TEST001',11,REPEAT('a',64),REPEAT('b',64),JSON_ARRAY())""",
    )
    assert sql(config, "SELECT version_num FROM alembic_version") == [(OLD,)]


def history(config):
    return [
        sql(
            config,
            """SELECT id,username,real_name,phone,email,password_hash,password_version,
            status,must_change_password,created_by,created_at,updated_at,password_updated_at
            FROM admin_users ORDER BY id""",
        ),
        *(
            sql(config, f"SELECT * FROM {table} ORDER BY id")
            for table in ("operation_logs", "medical_institution", "raw_import_batch")
        ),
    ]


@contextmanager
def watch_ddl(*, interrupt=False):
    seen = []

    def observe(conn, cursor, statement, parameters, context, many):
        if (
            statement.lstrip()
            .upper()
            .startswith(("ALTER ", "CREATE ", "DROP ", "RENAME ", "TRUNCATE "))
        ):
            seen.append(statement)
            if interrupt:
                raise RuntimeError("S1 simulated interruption after DDL")

    event.listen(Engine, "after_cursor_execute", observe)
    try:
        yield seen
    finally:
        event.remove(Engine, "after_cursor_execute", observe)


def assert_migrated(config):
    head = ScriptDirectory.from_config(Config(INI)).get_current_head()
    assert head and head != OLD, "S1 needs an RBAC migration after the ODS dispatch revision"
    assert sql(config, "SELECT version_num FROM alembic_version") == [(head,)]
    assert TABLES <= {name for (name,) in sql(config, "SHOW TABLES")}
    assert TABLES <= set(Base.metadata.tables)
    assert {"is_admin", "version"} <= set(Base.metadata.tables["admin_users"].c.keys())


@pytest.mark.parametrize("target", [None, 99, 33], ids=["missing", "unknown", "disabled"])
def test_preflight_before_first_ddl(isolated, target):
    legacy(isolated)
    before = history(isolated)
    with watch_ddl() as seen:
        with pytest.raises(RuntimeError, match="rbac_admin_id"):
            upgrade(admin=target)
    assert not seen
    assert sql(isolated, "SELECT version_num FROM alembic_version") == [(OLD,)]
    assert history(isolated) == before


def test_explicit_active_account_and_replay(isolated):
    legacy(isolated)
    before = history(isolated)
    upgrade(admin=22)
    assert_migrated(isolated)
    assert history(isolated) == before
    assert sql(isolated, "SELECT id,is_admin,version FROM admin_users ORDER BY id") == [
        (11, 0, 1),
        (22, 1, 1),
        (33, 0, 1),
    ]
    for table in TABLES:
        assert not sql(isolated, f"SELECT * FROM {table}")
    sql(isolated, "UPDATE admin_users SET is_admin=(id=11)")
    seed_roles(isolated)
    grants = {t: sorted(sql(isolated, f"SELECT * FROM {t}")) for t in TABLES}
    assert all(grants.values())
    upgrade(admin=22)
    assert sql(isolated, "SELECT id FROM admin_users WHERE is_admin=1") == [(11,)]
    assert {t: sorted(sql(isolated, f"SELECT * FROM {t}")) for t in TABLES} == grants
    assert history(isolated) == before


def seed_roles(isolated):
    sql(
        isolated,
        """INSERT INTO departments(id,name,created_at,updated_at)
        VALUES (1,'D1',NOW(),NOW()),(2,'D2',NOW(),NOW())""",
        """INSERT INTO roles(id,department_id,name,created_at,updated_at)
        VALUES (10,1,'R1',NOW(),NOW()),(11,1,'R2',NOW(),NOW()),(20,2,'R1',NOW(),NOW())""",
        "INSERT INTO user_departments(user_id,department_id) VALUES (11,1),(11,2),(22,2)",
        """INSERT INTO user_roles(user_id,department_id,role_id)
        VALUES (11,1,10),(11,1,11),(11,2,20)""",
        "INSERT INTO role_permissions(role_id,permission_code) "
        "VALUES (10,'ods.view'),(20,'ods.view')",
    )


def test_relations_and_constraints(isolated):
    upgrade()
    assert_migrated(isolated)
    sql(isolated, account(11), account(22))
    seed_roles(isolated)
    assert sql(isolated, "SELECT is_admin,version FROM admin_users") == [(0, 1), (0, 1)]
    assert sql(isolated, "SELECT DISTINCT status,version FROM roles") == [(1, 1)]
    assert sql(isolated, "SELECT DISTINCT status,version FROM departments") == [(1, 1)]
    for errno, invalid in [
        (1452, "INSERT INTO user_roles(user_id,department_id,role_id) VALUES(22,1,10)"),
        (1452, "INSERT INTO user_roles(user_id,department_id,role_id) VALUES(11,2,10)"),
        (1452, "INSERT INTO user_departments(user_id,department_id) VALUES(99,1)"),
        (1452, "INSERT INTO user_departments(user_id,department_id) VALUES(22,99)"),
        (1452, "INSERT INTO role_permissions(role_id,permission_code) VALUES(99,'ods.view')"),
        (1062, "INSERT INTO user_departments(user_id,department_id) VALUES(11,1)"),
        (1062, "INSERT INTO user_roles(user_id,department_id,role_id) VALUES(11,1,10)"),
        (1062, "INSERT INTO role_permissions(role_id,permission_code) VALUES(10,'ods.view')"),
        (1062, "UPDATE departments SET name='D1' WHERE id=2"),
        (1062, "UPDATE roles SET name='R1' WHERE id=11"),
        (1451, "DELETE FROM roles WHERE id=10"),
        (1451, "DELETE FROM departments WHERE id=1"),
        (1451, "DELETE FROM admin_users WHERE id=11"),
    ]:
        with pytest.raises(IntegrityError) as exc:
            sql(isolated, invalid)
        assert exc.value.orig.args[0] == errno, invalid
    query = "SELECT role_id FROM user_roles WHERE user_id=11 ORDER BY role_id"
    sql(
        isolated,
        "UPDATE departments SET status=0 WHERE id=1",
        "UPDATE roles SET status=0 WHERE id=10",
    )
    assert sql(isolated, query) == [(10,), (11,), (20,)]
    sql(isolated, "DELETE FROM user_departments WHERE user_id=11 AND department_id=1")
    with pytest.raises(IntegrityError):
        sql(isolated, "DELETE FROM departments WHERE id=1")
    sql(isolated, "INSERT INTO user_departments(user_id,department_id) VALUES (11,1)")
    assert sql(isolated, query) == [(20,)]
    sql(isolated, "DELETE FROM roles WHERE department_id=1")
    assert sql(isolated, "SELECT role_id FROM role_permissions") == [(20,)]
    with pytest.raises(IntegrityError):
        sql(isolated, "DELETE FROM departments WHERE id=1")


def restore_fixture(config, snapshot):
    """Restore only the current scenario's tiny synthetic schema, including Alembic state."""

    async def rebuild():
        engine = create_engine(config)
        try:
            async with engine.begin() as db:
                name = await db.scalar(text("SELECT DATABASE()"))
                assert name == config.mysql_database and re.fullmatch(
                    r"rbactest[0-9a-f]{24}|test_[0-9a-f]{16}", name
                )
                current = set(await db.scalars(text("SHOW TABLES")))
                assert current <= set(snapshot) | TABLES
                await db.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
                try:
                    for table in sorted(current):
                        assert re.fullmatch("[a-z_]+", table)
                        await db.exec_driver_sql(f"DROP TABLE `{table}`")
                    for ddl, _rows in snapshot.values():
                        await db.exec_driver_sql(ddl)
                    for table, (_, rows) in snapshot.items():
                        if rows:
                            values = ",".join(["%s"] * len(rows[0]))
                            await db.exec_driver_sql(
                                f"INSERT INTO `{table}` VALUES ({values})",
                                [tuple(row) for row in rows],
                            )
                finally:
                    await db.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")
        finally:
            await engine.dispose()

    asyncio.run(rebuild())


def snapshot_fixture(config):
    return {
        t: (sql(config, f"SHOW CREATE TABLE `{t}`")[0][1], sql(config, f"SELECT * FROM `{t}`"))
        for (t,) in sql(config, "SHOW TABLES")
    }


def test_backup_round_trip(isolated):
    legacy(isolated)
    snapshot = snapshot_fixture(isolated)
    before = history(isolated)
    sql(isolated, "ALTER TABLE admin_users ADD interrupted INT NULL")
    restore_fixture(isolated, snapshot)
    assert history(isolated) == before
    assert sql(isolated, "SELECT version_num FROM alembic_version") == [(OLD,)]
    assert not sql(isolated, "SHOW COLUMNS FROM admin_users LIKE 'interrupted'")


def test_interrupted_schema_is_not_ready(isolated, monkeypatch):
    legacy(isolated)
    before = history(isolated)
    snapshot = snapshot_fixture(isolated)
    with watch_ddl(interrupt=True), pytest.raises(RuntimeError, match="S1 simulated interruption"):
        upgrade(admin=22)
    assert history(isolated) == before
    # Only the local deployment guard is substituted, never the database connection.
    monkeypatch.setattr(local_setup, "require_local", lambda config: None)
    assert asyncio.run(local_setup.database_state(isolated, check_columns=True)) == "outdated"
    with watch_ddl() as seen:
        with pytest.raises(RuntimeError, match="rbac_admin_id"):
            upgrade()
    assert not seen
    assert history(isolated) == before
    restore_fixture(isolated, snapshot)
    assert history(isolated) == before
    upgrade(admin=22)
    assert_migrated(isolated)
    assert sql(isolated, "SELECT id,status FROM admin_users WHERE is_admin=1") == [(22, 1)]
    assert history(isolated) == before


def test_identity_revision_revalidates_and_rolls_back(isolated, monkeypatch):
    legacy(isolated)
    before = history(isolated)
    scripts = ScriptDirectory.from_config(Config(INI))
    head = scripts.get_current_head()
    assert head and head != OLD, "S1 requires an identity revision after the schema"
    identity = scripts.get_revision(head).down_revision
    assert identity == "20261222_02"
    schema = scripts.get_revision(identity).down_revision
    assert schema and schema != OLD
    upgrade(schema, admin=22)
    assert TABLES <= {t for (t,) in sql(isolated, "SHOW TABLES")}
    monkeypatch.setattr(local_setup, "require_local", lambda config: None)

    def pending():
        assert sql(isolated, "SELECT version_num FROM alembic_version") == [(schema,)]
        assert sql(isolated, "SELECT id FROM admin_users WHERE is_admin=1") == []
        assert asyncio.run(local_setup.database_state(isolated, check_columns=True)) == "outdated"

    pending()
    sql(isolated, "UPDATE admin_users SET status=0 WHERE id=22")
    with pytest.raises(RuntimeError, match="rbac_admin_id"):
        upgrade(admin=22)
    pending()
    assert sql(isolated, "SELECT status FROM admin_users WHERE id=22") == [(0,)]
    sql(isolated, "UPDATE admin_users SET status=1 WHERE id=22")

    def fail_after_grant(conn, cursor, statement, parameters, context, many):
        normalized = statement.lower().replace("`", "").strip()
        if normalized.startswith("update admin_users") and "is_admin" in normalized:
            assert cursor.rowcount > 0
            raise RuntimeError("S1 interrupt identity grant")

    event.listen(Engine, "after_cursor_execute", fail_after_grant)
    try:
        with pytest.raises(RuntimeError, match="S1 interrupt identity grant"):
            upgrade(admin=22)
    finally:
        event.remove(Engine, "after_cursor_execute", fail_after_grant)
    pending()
    assert history(isolated) == before
    upgrade(admin=22)
    assert_migrated(isolated)
    assert sql(isolated, "SELECT id,status FROM admin_users WHERE is_admin=1") == [(22, 1)]
    assert history(isolated) == before


def test_explicit_first_admin_and_concurrent_start(isolated, monkeypatch):
    upgrade()
    assert not sql(isolated, "SELECT id FROM admin_users")
    with pytest.raises(RuntimeError, match="local development"):
        bootstrap.require_local(isolated)
    monkeypatch.setattr(bootstrap, "require_local", lambda config: None)
    monkeypatch.setattr(bootstrap, "_consume_request", lambda request_id: "fixture-hash")

    async def start():
        engine = create_engine(isolated)
        try:
            sessions = session_factory(engine)
            with pytest.raises(RuntimeError, match="Missing local initialization"):
                await bootstrap.initialize_local_admin(isolated, sessions)
            async with sessions() as session:
                assert not await session.scalar(text("SELECT COUNT(*) FROM admin_users"))
            requests = [isolated.model_copy(update={"local_admin_request": c * 32}) for c in "ab"]
            gate = asyncio.Barrier(2)

            async def attempt(config):
                await gate.wait()
                await bootstrap.initialize_local_admin(config, sessions)

            results = await asyncio.wait_for(
                asyncio.gather(*(attempt(cfg) for cfg in requests), return_exceptions=True), 60
            )
            assert None in results, [type(result).__name__ for result in results]
            for result in results:
                if result is not None:
                    assert getattr(getattr(result, "orig", None), "args", (0,))[0] in (1213, 1062)
            async with sessions() as reader:
                assert (
                    await reader.execute(text("SELECT status,created_by FROM admin_users"))
                ).all() == [(1, None)]
                assert "is_admin" in set(
                    await reader.scalars(text("SHOW COLUMNS FROM admin_users"))
                )
                assert (await reader.execute(text("SELECT is_admin FROM admin_users"))).all() == [
                    (1,)
                ]
                first = (await reader.execute(text("SELECT * FROM admin_users"))).all()
            monkeypatch.setattr(
                bootstrap, "_consume_request", lambda _: pytest.fail("reused bootstrap")
            )
            await bootstrap.initialize_local_admin(requests[0], sessions)
            async with sessions() as reader:
                assert (await reader.execute(text("SELECT * FROM admin_users"))).all() == first
        finally:
            await engine.dispose()

    asyncio.run(start())
    assert sql(isolated, "SELECT status,created_by FROM admin_users") == [(1, None)]
    assert_migrated(isolated)
    assert sql(isolated, "SELECT is_admin FROM admin_users") == [(1,)]
