"""Opt in with PR_RBAC_MYSQL=1 and --mysql. The ordinary suite keeps its cold fixture."""

import os
import re
import secrets
import subprocess

import pytest

from app.core.config import Settings

DOCKER = ["docker", "--context", "desktop-linux"]
LABEL = '{{index .Labels "patientreplica.purpose"}}'


def docker(*args, stdin=None):
    return subprocess.run(
        [*DOCKER, *args], input=stdin, text=True, capture_output=True, check=True, timeout=60
    ).stdout.strip()


@pytest.fixture(scope="session")
def rbac_server():
    endpoint = docker(
        "context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}"
    )
    if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
        pytest.fail("Expected local Docker Desktop")
    volume = "pr-rbac-mysql84-data"
    if docker("volume", "inspect", "-f", LABEL, volume) != "rbac-test-v1":
        pytest.fail("Unexpected RBAC volume")
    template = (
        '{{.Id}} {{.State.Health.Status}} {{index .Config.Labels "patientreplica.purpose"}} '
        "{{range .Mounts}}{{.Name}}:{{.Destination}} {{end}}"
    )
    identity = docker("inspect", "--type", "container", "-f", template, "pr-rbac-mysql84")
    match = re.fullmatch(
        r"([0-9a-f]{64}) healthy rbac-test-v1 pr-rbac-mysql84-data:/var/lib/mysql", identity
    )
    if not match:
        pytest.fail("Expected healthy dedicated RBAC container and volume")
    cid = match[1]
    mapping = re.fullmatch(r"127\.0\.0\.1:(\d+)", docker("port", cid, "3306/tcp"))
    if not mapping or int(mapping[1]) in {3306, 13306}:
        pytest.fail("Expected private RBAC loopback port")
    key = docker("exec", cid, "cat", "/var/lib/mysql/public_key.pem").rstrip("\x00\r\n")
    return cid, int(mapping[1]), key


@pytest.fixture
def rbac_database(request):
    if not request.config.getoption("--mysql"):
        pytest.skip("Use --mysql for MySQL integration tests")
    if os.environ.get("PR_RBAC_MYSQL") != "1":
        yield request.getfixturevalue("mysql").settings
        return
    cid, port, public_key = request.getfixturevalue("rbac_server")

    def admin(statement):
        # Only the in-container socket client has administrative access.
        docker(
            "exec",
            "-i",
            cid,
            "sh",
            "-ec",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql --protocol=socket -uroot',
            stdin=statement,
        )

    # No underscores or percent signs in schema grants (MySQL wildcard syntax).
    name = "rbactest" + secrets.token_hex(12)
    password = secrets.token_hex(24)
    admin(f"CREATE DATABASE `{name}`")
    try:
        admin(f"CREATE USER '{name}'@'%' IDENTIFIED BY '{password}'")
        try:
            admin(f"GRANT ALL ON `{name}`.* TO '{name}'@'%'")
            yield Settings(
                _env_file=None,
                app_env="test",
                app_name="PatientReplica",
                log_level="INFO",
                mysql_host="127.0.0.1",
                mysql_port=port,
                mysql_database=name,
                mysql_user=name,
                mysql_password=password,
                mysql_server_public_key=public_key,
                db_connect_timeout=30,
            )
        finally:
            admin(f"DROP USER '{name}'@'%'")
    finally:
        admin(f"DROP DATABASE `{name}`")
