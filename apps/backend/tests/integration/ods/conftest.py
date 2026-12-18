"""Run migration commands only against the parent fixture's disposable MySQL."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]


@pytest.fixture
def migrate(mysql, tmp_path):
    cfg = mysql.settings
    assert cfg.app_env == "test" and cfg.mysql_host == "127.0.0.1"
    assert cfg.mysql_database == cfg.mysql_user and cfg.mysql_database.startswith("test_")
    root = tmp_path / "migration"
    for name in ("app", "migrations"):
        shutil.copytree(BACKEND / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(BACKEND / "alembic.ini", root)

    def run(*args, fail=False):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "alembic", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert (result.returncode != 0) == fail, result.stderr
        return result.stdout + result.stderr

    return run
