import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.mysql import create_engine

TABLE = "medical_institution"
OLD = "20261218_01"
INSTITUTION = "20261218_02"
SAMPLE = """INSERT INTO medical_institution(institution_code,institution_name,institution_type)
            VALUES ('MI000001','示例甲',1)"""


@pytest.mark.mysql
def test_institution_migration(mysql, tmp_path):
    root = Path(__file__).resolve().parents[2]
    for directory in ("app", "migrations"):
        shutil.copytree(
            root / directory, tmp_path / directory, ignore=shutil.ignore_patterns("__pycache__")
        )
    shutil.copy(root / "alembic.ini", tmp_path)

    def migrate(*args, fail=False):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert (result.returncode != 0) == fail, result.stderr
        return result.stdout + result.stderr

    async def check(stage):
        engine = create_engine(mysql.settings)
        try:
            async with engine.begin() as db:
                assert await db.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
                tables = set(await db.scalars(text("SHOW TABLES")))
                old = {"admin_users", "alembic_version", "operation_logs"}
                if stage == "old":
                    assert tables == old
                    await db.execute(
                        text("""INSERT INTO operation_logs
                        (event_id,operator_id,operator_name,action,success,request_id,created_at)
                        VALUES (UUID(),1,'测试员','auth.login',1,REPEAT('b',32),NOW(6))""")
                    )
                    return
                assert await db.scalar(text("SELECT operator_name FROM operation_logs")) == "测试员"
                if stage == "empty_downgrade":
                    assert tables == old
                    return
                expected = old | {TABLE}
                if await db.scalar(text("SELECT version_num FROM alembic_version")) != INSTITUTION:
                    expected |= {
                        "departments",
                        "roles",
                        "user_departments",
                        "user_roles",
                        "role_permissions",
                        "literature_disease",
                        "literature_source",
                        "raw_import_batch",
                        "raw_file",
                        "raw_file_sheet",
                        "raw_data_record",
                        "raw_import_task",
                        "raw_import_error",
                    }
                assert tables == expected
                if stage == "protected":
                    assert (
                        await db.scalar(text("SELECT institution_name FROM medical_institution"))
                        == "示例甲"
                    )
                    return
                inspector = await db.run_sync(lambda c: inspect(c).get_columns(TABLE))
                columns = {x["name"]: x for x in inspector}
                assert len(columns) == 13
                assert columns["id"]["autoincrement"]
                pk = await db.run_sync(lambda c: inspect(c).get_pk_constraint(TABLE))
                assert pk["constrained_columns"] == ["id"]
                assert columns["id"]["type"].unsigned and str(columns["id"]["type"]) == "BIGINT"
                assert {n for n, c in columns.items() if c["nullable"]} == {
                    "hospital_grade",
                    "province",
                    "city",
                    "contact_name",
                    "contact_phone",
                    "remark",
                }
                for field, length in {
                    "institution_code": 32,
                    "institution_name": 128,
                    "province": 32,
                    "city": 32,
                    "contact_name": 64,
                    "contact_phone": 32,
                    "remark": 255,
                }.items():
                    assert columns[field]["type"].length == length
                for field in ("institution_type", "hospital_grade", "status"):
                    assert str(columns[field]["type"]) == "TINYINT"
                for field in ("created_at", "updated_at"):
                    assert str(columns[field]["type"]) == "DATETIME"
                    assert "current_timestamp" in str(columns[field]["default"]).lower()
                assert "on update" in str(columns["updated_at"]["default"]).lower()
                await db.execute(text(SAMPLE))
                assert await db.scalar(text("SELECT status FROM medical_institution")) == 1
                for sql in (
                    SAMPLE.replace("示例甲", "示例乙"),
                    SAMPLE.replace("MI000001", "MI000002"),
                ):
                    with pytest.raises(IntegrityError) as exc:
                        await db.execute(text(sql))
                    assert exc.value.orig.args[0] == 1062
                for column, value in (
                    ("status", 2),
                    ("institution_type", 9),
                    ("hospital_grade", 11),
                ):
                    with pytest.raises(DBAPIError) as exc:
                        await db.execute(text(f"UPDATE medical_institution SET {column}={value}"))
                    assert exc.value.orig.args[0] == 3819
        finally:
            await engine.dispose()

    migrate("upgrade", OLD)
    asyncio.run(check("old"))
    migrate("upgrade", "head")
    assert "medical_institution" in migrate("upgrade", f"{OLD}:{INSTITUTION}", "--sql")
    migrate("check")
    assert "DROP TABLE" not in migrate("downgrade", f"{INSTITUTION}:{OLD}", "--sql", fail=True)
    migrate("downgrade", OLD)
    asyncio.run(check("empty_downgrade"))
    migrate("upgrade", "head")
    asyncio.run(check("new"))
    # Keep all institution assertions at head. Isolate only its populated downgrade guard.
    migrate("downgrade", INSTITUTION)
    version = migrate("current")
    assert "Cannot drop populated" in migrate("downgrade", OLD, fail=True)
    assert migrate("current") == version
    asyncio.run(check("protected"))
