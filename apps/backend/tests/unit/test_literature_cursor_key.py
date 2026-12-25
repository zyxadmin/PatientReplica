"""Public pagination contract and negative controls for the local launcher."""

import os
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import pytest
import uvicorn
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app import quickstart
from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.auth.tokens import Principal
from app.modules.literature.pagination import Pagination
from app.modules.literature.search_schema import PageConditions


def test_rebuild_and_independent_installations():
    first, other = (Fernet.generate_key().decode() for _ in range(2))

    def boot(value):
        return Pagination.configured(Settings(literature_cursor_key=value))

    conditions = PageConditions(source_id="1", source_version=3, page_size=20)

    def scope(session="a", filters=conditions):
        return Pagination.scope(Principal(7, 1, session, 50), filters, "COPD", "https://a.org")

    token, fingerprint, _ = boot(first).issue("private+mark", scope(), None)
    assert token and fingerprint and "private" not in token
    assert boot(first).open(token, scope()) == "private+mark"
    for key, binding in [
        (other, scope()),
        (first, scope("b")),
        (first, scope(filters=conditions.model_copy(update={"source_version": 4}))),
    ]:
        with pytest.raises(ApplicationError) as failure:
            boot(key).open(token, binding)
        assert failure.value.code == "CURSOR_INVALID"


@pytest.mark.parametrize("collision", ["csrf_secret", "captcha_secret", "rate_limit_secret"])
def test_existing_secrets_cannot_be_used_for_pagination(collision):
    key = Fernet.generate_key().decode()
    with pytest.raises(ApplicationError) as failure:
        Pagination.configured(
            Settings(literature_cursor_key=key).model_copy(update={collision: SecretStr(key)})
        )
    assert failure.value.code == "PAGINATION_UNAVAILABLE"


@pytest.mark.parametrize("legacy", [False, True])
def test_unmounted_launcher_keeps_login_but_cannot_take_ambient_key(
    monkeypatch, tmp_path, legacy, caplog, capsys
):
    if Path("/run/literature-key").exists():
        pytest.fail("run only outside a mounted API")
    # No real paths, key files, credentials, sockets, database or listener.
    for name in ("KEYS", "CACHE"):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setattr(quickstart, name, folder)
    for name in ("captcha", "rate", "csrf"):
        (quickstart.KEYS / name).write_text(name * 16)
    (quickstart.CACHE / "password").write_text("fixture")
    monkeypatch.setattr(quickstart, "locked", lambda folder: nullcontext())
    monkeypatch.setattr(quickstart, "state", lambda: "existing")
    monkeypatch.setenv("LITERATURE_EGRESS_SOCKET", "/run/literature/egress.sock")
    key = Fernet.generate_key().decode()
    if legacy:
        monkeypatch.setenv("LITERATURE_CURSOR_KEY", key)
        monkeypatch.setenv("LITERATURE_EGRESS_VERIFIED", "true")
    seen = []

    def launch(*args, **kwargs):
        settings = Settings()
        assert settings.jwt_active_kid == "local"
        assert settings.csrf_secret.get_secret_value() == "csrf" * 16
        seen.append(settings.literature_cursor_key is None)

    monkeypatch.setattr(uvicorn, "run", launch)
    with patch.dict(os.environ):
        quickstart.api()
    assert seen == [True], "unmounted local API accepted a key from its environment"
    assert {p.name for p in quickstart.KEYS.iterdir()} == {"captcha", "rate", "csrf"}
    output = capsys.readouterr()
    assert key not in caplog.text + output.out + output.err
