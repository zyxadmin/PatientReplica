import subprocess
import sys
from pathlib import Path

import pytest

from app.main import create_app
from scripts.export_openapi import BACKEND, TARGET, export, render


def test_reproducible_atomic_export_then_read_only_check(tmp_path):
    path = tmp_path / "contract.json"
    schema = create_app().openapi()
    assert export(schema, path, check=True) == 1
    assert not path.exists()
    assert export(schema, path, check=False) == 0
    first = path.read_bytes()
    assert first.endswith(b"\n")
    assert export(create_app().openapi(), path, check=False) == 0
    assert first == path.read_bytes()
    assert export(schema, path, check=True) == 0
    path.write_bytes(b"drift")
    assert export(schema, path, check=True) == 1
    assert path.read_bytes() == b"drift"
    del schema["paths"]["/api/v1/health/ready"]
    with pytest.raises(KeyError):
        export(schema, path, check=False)
    assert path.read_bytes() == b"drift"
    assert list(tmp_path.iterdir()) == [path]


def test_invalid_schema_rejected():
    doc = create_app().openapi()
    ready = doc["paths"]["/api/v1/health/ready"]["get"]
    ready["operationId"] = "health_live"
    with pytest.raises(ValueError, match="duplicate"):
        render(doc)
    ready["operationId"] = "health_ready"
    del ready["responses"]["503"]
    with pytest.raises(KeyError):
        render(doc)
    doc = create_app().openapi()
    del doc["components"]["schemas"]["Readiness"]
    with pytest.raises(KeyError):
        render(doc)


def test_cli_uses_project_path_without_reading_database_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MYSQL_PORT", "invalid")
    project = Path(__file__).resolve().parents[4]
    assert TARGET == project / "packages/contracts/admin-api/openapi.json"
    before = TARGET.stat().st_mtime_ns
    subprocess.run(
        [sys.executable, BACKEND / "scripts/export_openapi.py", "--check"],
        cwd=tmp_path,
        check=True,
    )
    assert TARGET.stat().st_mtime_ns == before
