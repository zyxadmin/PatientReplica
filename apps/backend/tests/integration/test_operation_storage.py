import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.db.mysql import create_engine


@pytest.mark.mysql
def test_upgrade_and_idempotence(mysql, tmp_path):
    backend = Path(__file__).resolve().parents[2]
    shutil.copy(backend / "alembic.ini", tmp_path)
    for folder in ("app", "migrations"):
        shutil.copytree(
            backend / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__")
        )

    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=tmp_path, check=True, timeout=45
        )

    async def run(seed):
        engine = create_engine(mysql.settings)
        try:
            async with engine.begin() as conn:
                if seed:
                    await conn.execute(
                        text("""INSERT INTO admin_users
                    (username,real_name,phone,password_hash,created_at,updated_at,password_updated_at)
                    VALUES ('example','示例','13900000001','fixture',NOW(),NOW(),NOW())""")
                    )
                    return
                assert await conn.scalar(text("SELECT username FROM admin_users")) == "example"
                assert set(await conn.scalars(text("SHOW TABLES"))) == {
                    "admin_users",
                    "departments",
                    "roles",
                    "user_departments",
                    "user_roles",
                    "role_permissions",
                    "literature_disease",
                    "literature_source",
                    "operation_logs",
                    "medical_institution",
                    "alembic_version",
                    "raw_import_batch",
                    "raw_file",
                    "raw_file_sheet",
                    "raw_data_record",
                    "raw_import_task",
                    "raw_import_error",
                }
                columns = await conn.run_sync(lambda c: inspect(c).get_columns("operation_logs"))
                assert {x["name"] for x in columns} == {
                    "id",
                    "event_id",
                    "operator_id",
                    "operator_name",
                    "ip_address",
                    "action",
                    "success",
                    "details",
                    "request_id",
                    "created_at",
                }
                assert {x["name"] for x in columns if x["nullable"]} == {"ip_address", "details"}
                insert = text("""INSERT INTO operation_logs
                (event_id,operator_id,operator_name,action,success,request_id,created_at)
                VALUES (:eid,42,'原姓名','auth.login',1,REPEAT('b',32),
                    '2026-12-18 10:11:12.123456')""")
                await conn.execute(insert, {"eid": "a" * 32})
                await conn.execute(insert, {"eid": "b" * 32})
                with pytest.raises(IntegrityError) as dup:
                    await conn.execute(insert, {"eid": "a" * 32})
                assert dup.value.orig.args[0] == 1062
                assert await conn.scalar(text("SELECT COUNT(*) FROM operation_logs")) == 2
                assert (
                    await conn.scalar(text("SELECT MIN(created_at) FROM operation_logs"))
                ).microsecond == 123456
        finally:
            await engine.dispose()

    migrate("upgrade", "20261217_01")
    asyncio.run(run(True))
    migrate("-x", "rbac_admin_id=1", "upgrade", "head")
    migrate("check")
    asyncio.run(run(False))
