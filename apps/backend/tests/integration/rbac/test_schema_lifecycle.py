"""Additional checks for the current checkout. Keep the frozen S1 cases unchanged."""

import asyncio

import pytest
from alembic import command
from alembic.config import Config

from app import local_setup
from tests.integration.rbac.test_rbac_migration import (
    INI,
    OLD,
    account,
    isolated,  # noqa: F401
    snapshot_fixture,
    sql,
    upgrade,
    watch_ddl,
)
from tests.integration.rbac.test_rbac_migration import pytestmark as migration_marks

# The isolated fixture also needs its module's per-test cold-container scope.
pytestmark = migration_marks


def test_model_matches_mysql_and_only_empty_downgrade(isolated, monkeypatch):  # noqa: F811
    monkeypatch.setattr(local_setup, "require_local", lambda config: None)
    config = Config(INI)
    upgrade()
    assert asyncio.run(local_setup.database_state(isolated, check_columns=True)) == "empty"
    command.check(config)
    command.downgrade(config, OLD)
    assert sql(isolated, "SELECT version_num FROM alembic_version") == [(OLD,)]
    assert not sql(isolated, "SHOW COLUMNS FROM admin_users LIKE 'is_admin'")
    sql(isolated, account(11))
    upgrade(admin=11)
    with pytest.raises(RuntimeError, match="populated RBAC"):
        command.downgrade(config, OLD)
    assert sql(isolated, "SELECT id,is_admin FROM admin_users") == [(11, 1)]
    assert sql(isolated, "SELECT version_num FROM alembic_version") == [("20261224_01",)]
    assert asyncio.run(local_setup.database_state(isolated, check_columns=True)) == "existing"
    sql(isolated, "UPDATE admin_users SET status=0")
    with pytest.raises(RuntimeError, match="No active administrator"):
        asyncio.run(local_setup.database_state(isolated, check_columns=True))


def test_preflight_precedes_older_ods_ddl(isolated):  # noqa: F811
    upgrade("20261218_03")
    sql(isolated, account(11), account(22, status=0))
    before = snapshot_fixture(isolated)
    for target in (None, 22, 99):
        with watch_ddl() as seen, pytest.raises(RuntimeError, match="rbac_admin_id"):
            upgrade(admin=target)
        assert not seen
        assert snapshot_fixture(isolated) == before
    upgrade(admin=11)
    assert sql(isolated, "SELECT id,is_admin FROM admin_users ORDER BY id") == [(11, 1), (22, 0)]
