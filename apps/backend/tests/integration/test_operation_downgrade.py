import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.mysql
def test_preserve_history(mysql, tmp_path):
    root = Path(__file__).resolve().parents[2]
    for name in ("app", "migrations"):
        shutil.copytree(root / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(root / "alembic.ini", tmp_path)

    def run(*args, fail=False):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=45,
        )
        assert (result.returncode != 0) == fail
        return result.stdout + result.stderr

    sql = run("downgrade", "20261218_01:20261217_01", "--sql", fail=True)
    assert "Verify empty operation history online" in sql and "DROP TABLE" not in sql
    run("upgrade", "head")
    run("downgrade", "20261217_01")
    run("upgrade", "head")

    def query(statement):
        return subprocess.check_output(
            [
                "docker",
                "--context",
                "desktop-linux",
                "exec",
                "-i",
                mysql.container_id,
                "sh",
                "-ec",
                'MYSQL_PWD="$MYSQL_PASSWORD" mysql -N -u"$MYSQL_USER" "$MYSQL_DATABASE"',
            ],
            input=statement + ";",
            text=True,
            timeout=10,
        ).strip()

    query("""INSERT INTO operation_logs
        (event_id,operator_id,operator_name,action,success,request_id,created_at)
        VALUES (UUID(),1,'sample','auth.login',1,REPEAT('a',32),UTC_TIMESTAMP(6))""")
    assert "Cannot drop populated" in run("downgrade", "20261217_01", fail=True)
    assert query("SELECT operator_name FROM operation_logs") == "sample"
    assert query("SELECT version_num FROM alembic_version") == "20261218_01"
