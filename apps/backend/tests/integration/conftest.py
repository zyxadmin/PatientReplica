"""Only a freshly created local Docker container may be used by integration tests."""

import os
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass

import pytest

from app.core.config import Settings


def docker(*args, env=None):
    return subprocess.check_output(
        ["docker", "--context", "desktop-linux", *args], text=True, env=env, timeout=90
    ).strip()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class TestDatabase:
    container_id: str
    settings: Settings

    def wait(self):
        for _ in range(90):
            state = docker("inspect", "-f", "{{.State.Health.Status}}", self.container_id)
            if state == "healthy":
                return
            time.sleep(1)
        pytest.fail("Isolated MySQL did not become healthy")

    def stop(self):
        docker("stop", self.container_id)
        assert docker("inspect", "-f", "{{.State.Running}}", self.container_id) == "false"

    def start(self):
        docker("start", self.container_id)
        self.wait()

    def pause(self):
        docker("pause", self.container_id)

    def unpause(self):
        docker("unpause", self.container_id)


@pytest.fixture(scope="module")
def database(request):
    if not request.config.getoption("--mysql"):
        pytest.skip("Pass --mysql for the isolated Docker tests")
    pipe = docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
    if pipe != "npipe:////./pipe/dockerDesktopLinuxEngine":
        pytest.fail("Expected local Docker Desktop Linux engine")

    port = free_port()
    token = secrets.token_hex(8)
    user = "test_" + token
    credentials = {
        "MYSQL_USER": user,
        "MYSQL_DATABASE": user,
        "MYSQL_PASSWORD": secrets.token_hex(24),
        "MYSQL_ROOT_PASSWORD": secrets.token_hex(24),
    }
    settings = Settings(
        _env_file=None,
        app_name="PatientReplica",
        app_env="test",
        log_level="INFO",
        mysql_host="127.0.0.1",
        mysql_port=port,
        mysql_user=user,
        mysql_database=user,
        mysql_password=credentials["MYSQL_PASSWORD"],
        mysql_server_public_key=None,
        db_connect_timeout=3,
        db_pool_size=3,
        db_max_overflow=0,
    )
    # No bind mounts. The image's anonymous data volume survives stop/start only.
    name = "patient-replica-test-" + token
    container_id = docker(
        "create",
        "--name",
        name,
        "--pull=never",
        "-p",
        f"127.0.0.1:{port}:3306",
        *(f"--env={key}" for key in credentials),
        "--health-cmd",
        # The app must authenticate against a cold caching_sha2_password cache.
        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -h127.0.0.1 -uroot -e "SELECT 1"',
        "--health-interval=1s",
        "--health-retries=60",
        "mysql:8.4",
        env={**os.environ, **credentials},
    )
    try:
        db = TestDatabase(container_id, settings)
        db.start()
        assert docker("port", container_id, "3306/tcp") == f"127.0.0.1:{port}"
        # MySQL can append a C-string terminator to its PEM file.
        key = docker("exec", container_id, "cat", "/var/lib/mysql/public_key.pem").rstrip("\x00")
        db.settings = Settings(
            _env_file=None, **{**settings.model_dump(), "mysql_server_public_key": key}
        )
        print(f"Cold MySQL container {container_id[:12]} with separate root health probe")
        yield db
    finally:
        docker("rm", "-fv", container_id)


@pytest.fixture
def mysql(database, monkeypatch):
    config = database.settings
    for field, value in config.model_dump().items():
        # Only forward the isolated database settings and application identity.
        # Unrelated defaults may not have a string representation valid for dotenv.
        if field not in {"app_name", "app_env", "log_level"} and not field.startswith(
            ("mysql_", "db_")
        ):
            continue
        if field == "mysql_password":
            value = value.get_secret_value()
        monkeypatch.setenv(field.upper(), str(value))
    return database
