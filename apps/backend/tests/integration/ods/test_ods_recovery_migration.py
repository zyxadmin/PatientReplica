"""4A migration checks. Module-scoped disposable database, no application bootstrap."""

import asyncio

import pytest
from sqlalchemy import inspect, text
from test_ods_migration import BASE, COLUMNS, ODS_HEAD, RBAC_TABLES, schema

from app.db.mysql import create_engine

OLD = "20261218_03"
NEW = {
    "dispatch_attempts",
    "next_dispatch_at",
    "last_confirmed_at",
    "lease_expires_at",
    "triggered_by",
}


def snapshot(conn, current):
    inspector = inspect(conn)
    expected = BASE | COLUMNS.keys()
    if current == "20261224_01":
        expected |= {"literature_source", "literature_disease"}
    if current in {"20261222_02", "20261224_01"}:
        expected |= RBAC_TABLES
    assert set(inspector.get_table_names()) == expected
    schema(conn)
    cols = {c["name"]: c for c in inspector.get_columns("raw_import_task")}
    expressions = {}
    for table, keys in (
        ("raw_import_task", ["active_file_id"]),
        ("raw_import_error", ["sheet_id", "open_row_no"]),
    ):
        assert any(i["unique"] and keys == i["column_names"] for i in inspector.get_indexes(table))
        key = keys[-1]
        computed = next(c for c in inspector.get_columns(table) if c["name"] == key)["computed"]
        assert computed["sqltext"]
        expressions[key] = computed
    return cols, expressions


def verify(cols, previous):
    assert set(cols) == previous | NEW
    assert not cols["dispatch_attempts"]["nullable"]
    assert cols["dispatch_attempts"]["type"].unsigned
    assert cols["triggered_by"]["type"].unsigned
    assert cols["triggered_by"]["nullable"]
    for key in ("next_dispatch_at", "last_confirmed_at", "lease_expires_at"):
        assert cols[key]["nullable"] and cols[key]["type"].fsp == 6


async def run(mysql, *statements):
    engine = create_engine(mysql.settings)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
            for sql in statements:
                await db.execute(text(sql))
            current = await db.scalar(text("SELECT version_num FROM alembic_version"))
            cols, expressions = await db.run_sync(snapshot, current)
            baseline = []
            for table in sorted((BASE | COLUMNS.keys()) - {"alembic_version"}):
                names = "*" if table != "raw_import_task" else ",".join(sorted(set(cols) - NEW))
                baseline.append(
                    (await db.execute(text(f"SELECT {names} FROM {table} ORDER BY id"))).all()
                )
            return current, cols, (expressions, baseline)
    finally:
        await engine.dispose()


@pytest.mark.mysql
def test_old_history_upgrade_reentry_and_protected_downgrade(mysql, migrate):
    migrate("upgrade", OLD)
    _, old, before = asyncio.run(
        run(
            mysql,
            """INSERT INTO medical_institution
        (id,institution_code,institution_name,institution_type,status)
        VALUES(1,'MI000001','虚构医院',1,1)""",
            """INSERT INTO raw_import_batch
        (id,institution_id,batch_no,created_by,key_hash,request_hash,receipt)
        VALUES(1,1,'T10',1,REPEAT('a',64),REPEAT('b',64),JSON_OBJECT())""",
            """INSERT INTO raw_file(id,batch_id,institution_id,file_name,file_type,
        file_path,file_size,file_hash,uploaded_by,status)
        VALUES (1,1,1,'a.xlsx','XLSX','a.xlsx',1,REPEAT('c',64),1,0),
        (2,1,1,'b.xlsx','XLSX','b.xlsx',2,REPEAT('d',64),1,1),
        (3,1,1,'c.xlsx','XLSX','c.xlsx',3,REPEAT('e',64),1,2)""",
            """INSERT INTO raw_import_task(id,file_id,celery_task_id,status,success_rows)
        VALUES(1,1,'waiting',0,0),(2,2,'running',1,0),(3,3,'success',2,1)""",
            """INSERT INTO raw_file_sheet(id,file_id,sheet_no,sheet_name,sheet_type)
        VALUES(1,3,1,'业务表','BUSINESS')""",
            """INSERT INTO raw_data_record
        (batch_id,file_id,sheet_id,task_id,row_no,raw_data,cell_meta)
        VALUES(1,3,1,3,3,JSON_ARRAY('0001',NULL),JSON_OBJECT())""",
        )
    )
    assert not (NEW & old.keys())
    # Simulate an incompatible DDL remnant only on the fixture's throwaway database.
    if "20261218_03 (head)" not in migrate("current"):
        asyncio.run(run(mysql, "ALTER TABLE raw_import_task ADD triggered_by VARCHAR(7)"))
        migrate("upgrade", ODS_HEAD, fail=True)
        rev, partial, saved = asyncio.run(run(mysql))
        assert rev == OLD and saved == before and "triggered_by" in partial
        assert set(partial) == set(old) | {"triggered_by"}
        asyncio.run(run(mysql, "ALTER TABLE raw_import_task DROP COLUMN triggered_by"))
    migrate("upgrade", ODS_HEAD)
    head, cols, after = asyncio.run(run(mysql))
    assert before == after
    print("checked pre-4A waiting/running/success history; head", head)
    assert head != OLD, "4A: no incremental task migration after 20261218_03"
    verify(cols, set(old))
    migrate("upgrade", ODS_HEAD)

    async def verify_defaults():
        engine = create_engine(mysql.settings)
        try:
            async with engine.connect() as db:
                assert (
                    await db.execute(
                        text("""SELECT dispatch_attempts,next_dispatch_at,
                    last_confirmed_at,lease_expires_at,triggered_by FROM raw_import_task""")
                    )
                ).all() == [(0, None, None, None, None)] * 3
        finally:
            await engine.dispose()

    asyncio.run(verify_defaults())
    failure = migrate("downgrade", "20261218_02", fail=True)
    assert "Cannot drop populated" in failure
    revision, remaining, history = asyncio.run(run(mysql))
    assert revision == head and history == before
    verify(remaining, set(old))
    asyncio.run(verify_defaults())
    migrate("upgrade", "head")
    migrate("check")
    revision, current, history = asyncio.run(run(mysql))
    assert revision == "20261224_01" and history == before
    verify(current, set(old))
    asyncio.run(verify_defaults())
