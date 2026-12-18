import os

import pytest

from app.core.config import Settings


def pytest_addoption(parser):
    parser.addoption("--mysql", action="store_true", help="Start a disposable Docker MySQL server")


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    # Do not pick up a developer's database or credentials.
    names = {key.upper() for key in Settings.model_fields}
    for key in os.environ.copy():
        if key.upper() in names:
            monkeypatch.delenv(key)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
