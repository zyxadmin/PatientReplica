"""Protect the last pre-ODS revision and the six-table upgrade as one unit."""

import asyncio

import pytest
from sqlalchemy import inspect, text

from app.db.mysql import create_engine

OLD = "20261218_02"
ODS_HEAD = "20261221_01"
RBAC_TABLES = {"departments", "roles", "user_departments", "user_roles", "role_permissions"}
BASE = {"alembic_version", "medical_institution", "operation_logs", "admin_users"}
COLUMNS = {
    "raw_import_batch": "id batch_no institution_id batch_name data_start_date data_end_date "
    "status created_by created_at",
    "raw_file": "id batch_id institution_id file_name file_type file_hash file_size file_path "
    "active_hash scan_complete status voided_at voided_by void_reason uploaded_by",
    "raw_file_sheet": "id file_id sheet_no sheet_name sheet_type data_domain header_row "
    "header_end_row headers header_merges data_start_row scan_complete status",
    "raw_data_record": "id batch_id file_id sheet_id task_id row_no raw_data cell_meta",
    "raw_import_task": "id file_id task_type parent_task_id retry_count status total_rows "
    "success_rows failed_rows",
    "raw_import_error": "id file_id sheet_id task_id error_level severity row_no column_no "
    "error_stage error_code status",
}


def schema(connection):
    inspector = inspect(connection)
    for table, expected in COLUMNS.items():
        columns = {c["name"]: c for c in inspector.get_columns(table)}
        assert set(expected.split()) <= columns.keys(), table
        assert columns["id"]["type"].unsigned
        if table in ("raw_file_sheet", "raw_import_batch", "raw_file"):
            assert {"total_rows", "success_rows", "failed_rows"} <= columns.keys()
        if table == "raw_file":
            assert columns["active_hash"].get("computed")
            assert not columns["file_hash"]["nullable"]
        for field in {"headers", "header_merges", "raw_data", "cell_meta"} & columns.keys():
            assert str(columns[field]["type"]) == "JSON"
    for table, key in {
        "raw_import_batch": ["batch_no"],
        "raw_file": ["institution_id", "active_hash"],
        "raw_file_sheet": ["file_id", "sheet_no"],
        "raw_data_record": ["sheet_id", "row_no"],
    }.items():
        assert key in [i["column_names"] for i in inspector.get_indexes(table) if i["unique"]]


@pytest.mark.mysql
def test_upgrade_preserves_history_and_empty_rollback(mysql, migrate):
    async def check(stage):
        engine = create_engine(mysql.settings)
        try:
            async with engine.begin() as db:
                assert await db.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
                before = stage in {"old", "empty"}
                tables = set(await db.scalars(text("SHOW TABLES")))
                expected = BASE if before else BASE | COLUMNS.keys()
                if stage == "current":
                    expected = expected | RBAC_TABLES | {"literature_source", "literature_disease"}
                    assert await db.scalar(text("SELECT is_admin FROM admin_users")) == 1
                assert tables == expected
                if stage == "old":
                    await db.execute(
                        text("""INSERT INTO medical_institution
                        (institution_code,institution_name,institution_type)
                        VALUES ('MI000001','保留机构',1)""")
                    )
                    await db.execute(
                        text("""INSERT INTO admin_users
                        (username,real_name,phone,password_hash,created_at,updated_at,password_updated_at)
                        VALUES ('tester','测试员','13900000001','fixture',NOW(),NOW(),NOW())""")
                    )
                    await db.execute(
                        text("""INSERT INTO operation_logs
                        (event_id,operator_id,operator_name,action,success,request_id,created_at)
                        VALUES(UUID(),1,'测试员','auth.login',1,REPEAT('b',32),NOW(6))""")
                    )
                assert await db.scalar(text("SELECT username FROM admin_users")) == "tester"
                org = await db.scalar(text("SELECT institution_name FROM medical_institution"))
                assert org == "保留机构"
                assert await db.scalar(text("SELECT action FROM operation_logs")) == "auth.login"
                if not before:
                    await db.run_sync(schema)
        finally:
            await engine.dispose()

    migrate("upgrade", OLD)
    asyncio.run(check("old"))
    migrate("upgrade", ODS_HEAD)
    asyncio.run(check("upgraded"))
    sql = migrate("upgrade", f"{OLD}:{ODS_HEAD}", "--sql")
    assert all(f"CREATE TABLE {table} " in sql for table in COLUMNS)
    assert "DROP TABLE" not in migrate("downgrade", f"{ODS_HEAD}:{OLD}", "--sql", fail=True)
    migrate("downgrade", OLD)
    asyncio.run(check("empty"))
    migrate("upgrade", ODS_HEAD)
    asyncio.run(check("restored"))
    migrate("-x", "rbac_admin_id=1", "upgrade", "head")
    migrate("check")
    asyncio.run(check("current"))
