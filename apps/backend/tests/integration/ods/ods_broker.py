"""Disposable local RabbitMQ and a real, separately configured, solo worker."""

import os
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery import Celery
from kombu import Connection, Producer

from tests.integration.conftest import docker, free_port

QUEUE = "ods_imports"
TASK = "ods.import_file"
IMAGE = "rabbitmq:4-alpine@sha256:43337eefeadfb4e41a3ca19fc469f0bc93db4c318438767eea89c427c1bea657"
PUBLISH = Producer.publish


@pytest.fixture(scope="module")
def rabbit(database):
    assert database.settings.mysql_host == "127.0.0.1"
    assert (
        docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
        == "npipe:////./pipe/dockerDesktopLinuxEngine"
    )
    port = free_port()
    password = secrets.token_hex(24)
    cid = docker(
        "create",
        "--pull=never",
        "--name",
        "patient-replica-ods-" + secrets.token_hex(8),
        "--publish",
        f"127.0.0.1:{port}:5672",
        "--env",
        "RABBITMQ_DEFAULT_USER",
        "--env",
        "RABBITMQ_DEFAULT_PASS",
        IMAGE,
        env=os.environ | {"RABBITMQ_DEFAULT_USER": "backend", "RABBITMQ_DEFAULT_PASS": password},
    )
    try:
        docker("start", cid)
        assert docker("port", cid, "5672/tcp") == f"127.0.0.1:{port}"
        url = f"amqp://backend:{password}@127.0.0.1:{port}//"
        with Connection(url, connect_timeout=2) as c:
            c.ensure_connection(max_retries=40, interval_start=1, interval_step=0, interval_max=1)
        yield SimpleNamespace(url=url, port=str(port), password=password)
    finally:
        docker("rm", "-fv", cid)


@pytest.fixture
def transport(api, rabbit, tmp_path, monkeypatch, mysql):
    # T7 intake tests keep their no-broker guard. Only the opt-in stack uses real publishing.
    assert mysql.settings.mysql_database.startswith("test_") and mysql.settings.app_env == "test"
    with monkeypatch.context() as patch:
        patch.setattr(Producer, "publish", PUBLISH)
        fields = dict(
            PR_BROKER_HOST="127.0.0.1",
            PR_BROKER_PORT=rabbit.port,
            PR_BROKER_PASSWORD=rabbit.password,
            ODS_STORAGE_ROOT=str(api.root),
            ODS_DISPATCH_ENABLED="true",
            ODS_BATCH_ROWS="2",
        )
        for k, v in fields.items():
            patch.setenv(k, v)
        cfg = api.app.state.settings
        patch.setattr(
            api.app.state, "settings", cfg.model_copy(update={"ods_dispatch_enabled": True})
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "WINDIR",
                "USERPROFILE",
                "COMSPEC",
                "PATHEXT",
                "APP_ENV",
                "PYTHONUTF8",
                "PYTHONDONTWRITEBYTECODE",
                "MYSQL_HOST",
                "MYSQL_PORT",
                "MYSQL_USER",
                "MYSQL_DATABASE",
                "MYSQL_PASSWORD",
                "MYSQL_SERVER_PUBLIC_KEY",
            }
        }
        assert (
            env["MYSQL_HOST"] == "127.0.0.1"
            and env["MYSQL_DATABASE"] == mysql.settings.mysql_database
        )
        work = tmp_path / "migration"
        assert not (work / ".env").exists()
        shutil.copyfile(Path(__file__).with_name("ods_observer.py"), work / "ods_observer.py")
        client = Celery("test", broker=rabbit.url, set_as_current=False)
        client.conf.update(
            task_ignore_result=True, broker_transport_options={"confirm_publish": True}
        )
        try:
            with Connection(rabbit.url) as connection, connection.SimpleQueue(QUEUE) as queue:
                queue.clear()
                yield SimpleNamespace(client=client, queue=queue, work=work, env=env | fields)
        finally:
            client.close()


@contextmanager
def worker(stack, queue=QUEUE):
    name = "ods-" + secrets.token_hex(6) + "@localhost"
    capture = stack.work / (name + ".txt")
    with capture.open("wb") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "ods_observer.py",
                queue,
                name,
            ],
            cwd=stack.work,
            env=stack.env,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if b"UNREGISTERED QUEUE" in capture.read_bytes():
                    pytest.fail("ODS queue absent from production Celery configuration")
                assert proc.poll() is None, "Isolated worker stopped before registration"
                if b"ready." in capture.read_bytes():
                    break
                time.sleep(0.25)
            else:
                pytest.fail("Worker did not start")
            info = stack.client.control.inspect(destination=[name], timeout=6).registered()
            assert info and name in info
            if queue == QUEUE:
                assert TASK in info[name]
            yield set(info[name])
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=20)
            log.flush()
            output = capture.read_bytes()
            assert b"private-marker" not in output and b"001234" not in output
            assert stack.env["PR_BROKER_PASSWORD"].encode() not in output
            assert stack.env["MYSQL_PASSWORD"].encode() not in output
