import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_and_explicit_precedence(monkeypatch, tmp_path):
    assert Settings().mysql_password is None
    example = tmp_path / "example.env"
    example.write_text("DB_POOL_SIZE=2\n")
    assert Settings(_env_file=example).db_pool_size == 2
    monkeypatch.setenv("DB_POOL_SIZE", "3")
    assert Settings(_env_file=example).db_pool_size == 3
    assert Settings(_env_file=example, db_pool_size=4).db_pool_size == 4


def test_require_valid_configuration():
    with pytest.raises(ValidationError, match="MYSQL_HOST") as error:
        Settings(mysql_password="dummy-secret")
    assert "dummy-secret" not in str(error.value)
    with pytest.raises(ValidationError, match="MYSQL_DATABASE"):
        Settings(app_env="production")
    with pytest.raises(ValidationError, match="mysql_port"):
        Settings(mysql_port=65536)
    with pytest.raises(ValidationError, match="db_connect_timeout"):
        Settings(db_connect_timeout=0)
    with pytest.raises(ValueError, match="required"):
        Settings().database_url()


def test_database_url_preserves_special_characters():
    config = Settings(
        mysql_host="127.0.0.1",
        mysql_database="test_db",
        mysql_user="example",
        mysql_password="dummy@:/%#",
    )
    assert config.database_url().password == "dummy@:/%#"
    assert "dummy@" not in str(config)
    assert config.database_url().drivername == "mysql+asyncmy"


def test_reject_untrusted_local_auth_configuration():
    values = {
        "mysql_user": "example",
        "mysql_password": "dummy-secret",
        "mysql_database": "example",
        "mysql_server_public_key": "invalid",
    }
    with pytest.raises(ValidationError, match="Invalid MYSQL_SERVER_PUBLIC_KEY") as error:
        Settings(mysql_host="127.0.0.1", **values)
    assert "dummy-secret" not in str(error.value)
    with pytest.raises(ValidationError, match="limited to local"):
        Settings(mysql_host="db.example.org", **values)
    with pytest.raises(ValidationError, match="limited to local"):
        Settings(mysql_host="127.0.0.1", app_env="production", **values)
