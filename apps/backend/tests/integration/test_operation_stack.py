"""Opt-in isolated Compose exercise. Never use a pre-existing project or private config."""

import os
import secrets
import socket
import subprocess
import time
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[4] / "deploy"


def wait_for(check):
    for _ in range(60):
        if check():
            return
        time.sleep(1)
    pytest.fail("isolated operation log condition did not become true")


@pytest.mark.skipif(os.environ.get("PR_TEST_LOG_STACK") != "1", reason="requires Docker Desktop")
def test_stack(tmp_path):
    project = "pr-log-test-" + secrets.token_hex(8)
    state = tmp_path / "private"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    assert (
        subprocess.check_output(["docker", "context", "show"], text=True).strip() == "desktop-linux"
    )
    assert not os.environ.get("DOCKER_HOST")

    def local(action):
        subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                "./start-local.ps1",
                action,
                "-Project",
                project,
                "-State",
                str(state),
                "-Port",
                port,
            ],
            cwd=DEPLOY,
            check=True,
            timeout=420,
        )

    def dc(*args, code=None):
        env = dict(
            os.environ,
            BACKEND_IMAGE="patient-replica-backend:" + project,
            API_PORT=port,
            PR_LOCAL_KEYS=str(state / "keys"),
        )
        if (state / "mysql.pub").exists():
            env["MYSQL_SERVER_PUBLIC_KEY"] = (state / "mysql.pub").read_text()
        return subprocess.check_output(
            [
                "docker",
                "compose",
                "--env-file",
                str(state / "compose.env"),
                "-p",
                project,
                "-f",
                "compose.backend.yaml",
                "-f",
                "compose.local.yaml",
                *args,
            ],
            env=env,
            cwd=DEPLOY,
            text=True,
            input=code,
            timeout=90,
        ).strip()

    def sql(statement):
        return dc(
            "exec",
            "-T",
            "mysql",
            "sh",
            "-ec",
            'MYSQL_PWD="$MYSQL_PASSWORD" mysql -N -u"$MYSQL_USER" "$MYSQL_DATABASE"',
            code=statement + ";",
        )

    def send(eid):
        dc(
            "exec",
            "-T",
            "api",
            "python",
            "-",
            code=f"""
from app.modules.operation_logs.publisher import publish
publish(dict(operator_id=123, operator_name="before",event_id="{eid}",request_id="f"*32,
             action="auth.login",ip_address=None,success=True,details=None,
             created_at="2026-01-01T23:59:59.123456Z"))
""",
        )

    worker = "operation-log-worker"
    try:
        local("up")
        local("migrate")
        local("verify")
        dc(
            "exec",
            "-T",
            worker,
            "python",
            "-c",
            "import os;assert not any(k.startswith(('JWT_','REDIS_','CSRF_')) for k in os.environ)"
            ";assert not os.path.exists('/run/keys')",
        )
        dc("stop", worker)
        send("a" * 32)
        send("a" * 32)
        assert sql("SELECT COUNT(*) FROM operation_logs") == "0"
        dc("start", worker)
        send("b" * 32)
        wait_for(lambda: sql("SELECT COUNT(*) FROM operation_logs") == "2")
        assert sql("SELECT COUNT(DISTINCT event_id) FROM operation_logs") == "2"
        assert sql("SELECT MIN(created_at) FROM operation_logs") == "2026-01-01 23:59:59.123456"

        # Deny all app DB connections while the worker is processing.
        def lock(mode):
            dc(
                "exec",
                "-T",
                "mysql",
                "sh",
                "-ec",
                'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot',
                code=f"ALTER USER 'patient_replica_app'@'%' ACCOUNT {mode};",
            )

        lock("LOCK")
        send("c" * 32)
        wait_for(lambda: "operation_log_retry" in dc("logs", "--no-color", worker))
        dc("kill", worker)
        lock("UNLOCK")
        dc("start", worker)
        wait_for(lambda: sql("SELECT COUNT(*) FROM operation_logs") == "3")
        lock("LOCK")
        send("d" * 32)

        def dead():
            output = dc(
                "exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages"
            )
            return any(line.split() == ["operation_logs.dead", "1"] for line in output.splitlines())

        wait_for(dead)
        lock("UNLOCK")
        assert sql("SELECT COUNT(*) FROM operation_logs") == "3"
        logs = dc("logs", "--no-color", worker)
        assert all(
            x not in logs for x in ("Traceback", "Access denied", "password_hash", "operator_name")
        )
        dc("stop", "rabbitmq")
        dc(
            "exec",
            "-T",
            "api",
            "python",
            "-",
            code="""
import asyncio, time
from app.modules.operation_logs.publisher import Publisher
from app.modules.operation_logs.events import Event
from uuid import uuid4
async def check():
    p=Publisher()
    p.start()
    t=time.monotonic()
    p.submit(Event.model_validate(dict(operator_id=123, operator_name="before",
       event_id=str(uuid4()),request_id="f"*32,action="auth.login",ip_address=None,
       success=True,details=None,created_at="2026-01-01T23:59:59.123456Z")))
    await asyncio.sleep(.05)
    assert time.monotonic()-t<1
    await p.close()
    assert time.monotonic()-t<6
asyncio.run(check())
""",
        )
        dc(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "from urllib.request import urlopen;assert urlopen("
            "'http://127.0.0.1:8000/api/v1/health/ready',timeout=3).status==200",
        )
    finally:
        if (state / "compose.env").exists():
            dc("down", "--volumes", "--timeout", "5")
