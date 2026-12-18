"""Disposable Redis, opt in via PR_TEST_REDIS=1. Never use an application URL."""

import os
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass, field

import pytest
import pytest_asyncio

from app.core.config import Settings

IMAGE = "redis:8.2-alpine@sha256:c2f846a0f0768d6b8049518442de3de14b71e07e12a1450fcb2573602ac0dcf3"


def docker(*args, env=None):
    return subprocess.check_output(
        ["docker", "--context", "desktop-linux", *args], env=env, text=True, timeout=45
    ).strip()


@dataclass
class Instance:
    cid: str
    url: str = field(repr=False)

    def wait(self):
        for _ in range(60):
            if docker("inspect", "--format", "{{.State.Health.Status}}", self.cid) == "healthy":
                return
            time.sleep(0.25)
        pytest.fail("Temporary Redis not ready")

    def stop(self):
        docker("stop", self.cid)

    def restart(self):
        docker("start", self.cid)
        self.wait()


@pytest.fixture(scope="module")
def instance():
    if os.environ.get("PR_TEST_REDIS") != "1":
        pytest.skip("Set PR_TEST_REDIS=1 to run disposable Redis tests")
    pipe = docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
    assert pipe == "npipe:////./pipe/dockerDesktopLinuxEngine"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    secret = secrets.token_hex(24)
    cid = docker(
        "create",
        "--pull=never",
        "--name",
        "patient-replica-captcha-" + secrets.token_hex(8),
        "--publish",
        f"127.0.0.1:{port}:6379",
        "--env",
        "REDISCLI_AUTH",
        "--health-cmd",
        "redis-cli ping | grep -q PONG",
        "--health-interval=1s",
        "--health-retries=20",
        IMAGE,
        "sh",
        "-c",
        'exec redis-server --save "" --appendonly no --requirepass "$REDISCLI_AUTH"',
        env={**os.environ, "REDISCLI_AUTH": secret},
    )
    try:
        docker("start", cid)
        assert docker("port", cid, "6379/tcp") == f"127.0.0.1:{port}"
        db = Instance(cid, f"redis://:{secret}@127.0.0.1:{port}/0")
        db.wait()
        yield db
    finally:
        docker("rm", "-fv", cid)


@pytest.fixture
def config(instance, monkeypatch, isolated_settings):
    settings = {
        "APP_ENV": "test",
        "REDIS_URL": instance.url,
        "CAPTCHA_SECRET": secrets.token_hex(32),
        "RATE_LIMIT_SECRET": secrets.token_hex(32),
        "TRUSTED_ORIGINS": '["https://admin.example.test"]',
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def redis_db(instance):
    from redis.asyncio import Redis

    async with Redis.from_url(instance.url, socket_timeout=2, socket_connect_timeout=2) as db:
        assert await db.ping()
        assert (await db.info("server"))["redis_version"].startswith("8.2.")
        await db.flushdb()
        yield db
