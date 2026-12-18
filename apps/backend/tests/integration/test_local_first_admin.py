"""Opt-in clean local Docker installs. Only the copied login fixture has a known captcha."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from argon2 import PasswordHasher

ROOT = Path(__file__).resolve().parents[4]
pytestmark = pytest.mark.skipif(
    os.getenv("PR_TEST_FIRST_ADMIN") != "1", reason="requires disposable Docker Desktop projects"
)


def run(*args, cwd=None, env=None, data="", timeout=480):
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        text=True,
        input=data,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )


def docker(*args):
    result = run("docker", *args)
    result.check_returncode()
    return result.stdout.strip()


class Local:
    def __init__(self, root):
        self.project = "pr-first-" + secrets.token_hex(10)
        self.image = "patient-replica-backend:" + self.project
        self.state = root / "private state"
        self.state.mkdir()
        self.secret = self.state / "first-admin.password"
        self.password = "Test@" + secrets.token_hex(16) + "5"
        self.weak = "weak" + secrets.token_hex(12)
        self.secret.write_text(self.password, encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = str(sock.getsockname()[1])
        self.deploy = root / "deploy"
        self.deploy.mkdir()
        for name in ["start-local.ps1", "compose.local.yaml", "compose.backend.yaml"]:
            shutil.copy(ROOT / "deploy" / name, self.deploy)
        backend = root / "apps/backend"
        backend.mkdir(parents=True)
        for name in ["pyproject.toml", "uv.lock", "Dockerfile", "alembic.ini", ".dockerignore"]:
            shutil.copy(ROOT / "apps/backend" / name, backend)
        for name in ["app", "migrations"]:
            shutil.copytree(
                ROOT / "apps/backend" / name,
                backend / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*"),
            )
        self.backend = backend

    def local(self, action="up", *, prompt=None):
        args = ["pwsh", "-NoProfile", "-NonInteractive"]
        params = [action, "-Project", self.project, "-State", str(self.state), "-Port", self.port]
        if prompt is None:
            args.extend(["-File", "./start-local.ps1", *params])
        else:
            # A real Read-Host would need a terminal. Require masked input and supply it via stdin.
            args.extend(
                [
                    "-Command",
                    """
function Read-Host {
    param([string]$Prompt, [switch]$AsSecureString)
    if (!$AsSecureString) { throw 'Expected masked prompt' }
    Write-Host 'masked-input-requested'
    ConvertTo-SecureString ([Console]::ReadLine()) -AsPlainText -Force
}
& ./start-local.ps1 """
                    + " ".join(
                        p
                        if p in {"-Project", "-State", "-Port"}
                        else "'" + p.replace("'", "''") + "'"
                        for p in params
                    ),
                ]
            )
        result = run(*args, cwd=self.deploy, data=(prompt or "") + "\n")
        if (
            self.password in result.stdout
            or self.weak in result.stdout
            or (prompt and prompt in result.stdout)
        ):
            pytest.fail("local command disclosed password")
        return result

    def compose(self, *args, data=""):
        pin = self.state / "mysql.pub"
        env = dict(
            os.environ,
            BACKEND_IMAGE=self.image,
            API_PORT=self.port,
            PR_LOCAL_KEYS=str(self.state / "keys"),
            MYSQL_SERVER_PUBLIC_KEY=pin.read_text().strip() if pin.exists() else "",
        )
        result = run(
            "docker",
            "compose",
            "--env-file",
            str(self.state / "compose.env"),
            "-p",
            self.project,
            "-f",
            "compose.backend.yaml",
            "-f",
            "compose.local.yaml",
            *args,
            cwd=self.deploy,
            env=env,
            data=data,
        )
        if self.password in result.stdout or self.weak in result.stdout:
            pytest.fail("compose disclosed the password")
        return result

    def dc(self, *args, data=""):
        result = self.compose(*args, data=data)
        result.check_returncode()
        return result.stdout.strip()

    def sql(self, query):
        return self.dc(
            "exec",
            "-T",
            "mysql",
            "sh",
            "-ec",
            'MYSQL_PWD="$MYSQL_PASSWORD" mysql -NB --default-character-set=utf8mb4 '
            '-u"$MYSQL_USER" "$MYSQL_DATABASE"',
            data=query + ";\n",
        )

    def accounts(self):
        return self.sql("SELECT * FROM admin_users ORDER BY id")

    def writes(self):
        # MySQL handler counters include attempted writes, even if the transaction rolled back.
        return self.dc(
            "exec",
            "-T",
            "mysql",
            "sh",
            "-ec",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -NB -uroot',
            data="SELECT COUNT_INSERT,COUNT_UPDATE,COUNT_DELETE "
            "FROM performance_schema.table_io_waits_summary_by_table "
            "WHERE OBJECT_SCHEMA='patient_replica_dev' AND OBJECT_NAME='admin_users';\n",
        )

    def check_first(self):
        tables = set(self.sql("SHOW TABLES").splitlines())
        assert {
            "alembic_version",
            "admin_users",
            "operation_logs",
            "medical_institution",
            "raw_import_batch",
            "raw_file",
            "raw_file_sheet",
            "raw_import_task",
            "raw_data_record",
            "raw_import_error",
        } <= tables
        assert self.sql("SELECT version_num FROM alembic_version") == "20261218_03"
        assert self.sql("SELECT COUNT(*) FROM admin_users") == "1"
        assert (
            self.sql(
                "SELECT username,real_name,phone,email,created_by,status,password_version "
                "FROM admin_users"
            )
            == "zyx_admin\t系统管理员\t13900000000\tNULL\tNULL\t1\t1"
        )
        encoded = self.sql("SELECT password_hash FROM admin_users")
        assert encoded.startswith("$argon2id$")
        assert PasswordHasher().verify(encoded, self.password)
        self.dc("logs", "--no-color")
        self.accounts()
        for path in self.state.rglob("*"):
            if (
                path.is_file()
                and path != self.secret
                and self.password.encode() in path.read_bytes()
            ):
                pytest.fail("local initialization copied the password to persistent state")
        for service in ("api", "worker", "operation-log-worker"):
            cid = self.dc("ps", "-q", service)
            assert cid
            details = docker("inspect", cid)
            if self.password in details or self.weak in details:
                pytest.fail("long-lived container received a bootstrap secret")
            # Docker Desktop reports Windows paths or translated VM paths. Only allow
            # the two exact bind sources from this disposable project, never their parents.
            allowed = (self.backend / "app", self.state / "keys")
            for mount in json.loads(details)[0]["Mounts"]:
                if mount["Type"] == "bind":
                    source = mount["Source"].replace("\\", "/").rstrip("/").casefold()
                    assert any(source.endswith(path.as_posix()[2:].casefold()) for path in allowed)


@pytest.fixture
def stack(tmp_path, monkeypatch, request):
    assert not os.getenv("DOCKER_HOST")
    assert docker("context", "show") == "desktop-linux"
    assert docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}") == (
        "npipe:////./pipe/dockerDesktopLinuxEngine"
    )
    for name in list(os.environ):
        if name.startswith(("COMPOSE_", "PR_", "MYSQL_")):
            monkeypatch.delenv(name)
    temp = tempfile.TemporaryDirectory(dir=tmp_path)
    request.addfinalizer(temp.cleanup)
    local = Local(Path(temp.name))
    label = "label=com.docker.compose.project=" + local.project
    for kind in ("container", "volume", "network"):
        assert not docker(kind, "ls", "-aq" if kind == "container" else "-q", "--filter", label)
    assert not docker("image", "ls", "-q", local.image)
    try:
        yield local
    finally:
        if (local.state / "compose.env").is_file():
            local.dc("down", "--volumes", "--remove-orphans", "--timeout", "5")
        if docker("image", "ls", "-q", local.image):
            docker("image", "rm", local.image)
        local.secret.unlink(missing_ok=True)


def login(client, password, expected=200):
    image = client.post("login-captchas")
    assert image.status_code == 201
    response = client.post(
        "sessions",
        json={
            "username": "zyx_admin",
            "password": password,
            "captcha_id": image.json()["data"]["captcha_id"],
            "captcha_code": "A2BCD",
        },
    )
    assert response.status_code == expected
    if expected == 200:
        identity = response.json()["data"]
        assert identity["username"] == "zyx_admin"
        client.headers["X-CSRF-Token"] = identity["csrf_token"]


# Observe both sides of the real FastAPI lifespan in the disposable API only. Keep DB,
# Redis, keys and the first-start request identical for the production-mode control.
LIFESPAN_PROBE = """
from sqlalchemy import text

async def probe_count(config):
    engine = create_engine(config)
    try:
        async with engine.connect() as db:
            if not await db.scalar(text("SHOW TABLES LIKE 'alembic_version'")):
                return None
            assert await db.scalar(text('SELECT version_num FROM alembic_version')) == '20261218_03'
            return await db.scalar(text('SELECT COUNT(*) FROM admin_users'))
    finally:
        await engine.dispose()

original_lifespan = app.router.lifespan_context

@asynccontextmanager
async def observed_lifespan(application):
    config = Settings()
    before = await probe_count(config)
    if before == 0:
        # Only change the runtime mode. No production host, secrets or network.
        control = create_app(config.model_copy(update={'app_env': 'production'}))
        async with control.router.lifespan_context(control):
            assert await probe_count(config) == 0
    async with original_lifespan(application):
        if before == 0:
            assert await probe_count(config) == 1
            print('observed first account inside development lifespan', flush=True)
        yield

app.router.lifespan_context = observed_lifespan
"""


def test_clean_install_and_restarts(stack):
    # Only this disposable copy uses deterministic captcha generation, never the real checkout.
    with (stack.backend / "app/modules/auth/captcha.py").open("a", encoding="utf-8") as f:
        f.write("\ndef generate_code():\n    return 'A2BCD'\n")
    with (stack.backend / "app/main.py").open("a", encoding="utf-8") as f:
        f.write(LIFESPAN_PROBE)
    result = stack.local()
    assert result.returncode == 0, result.stdout[-1000:]
    stack.check_first()
    assert "observed first account inside development lifespan" in stack.dc("logs", "api")
    stack.secret.unlink()
    stack.local("verify").check_returncode()
    newer = "Later!" + secrets.token_hex(16) + "8"
    with httpx.Client(
        base_url=f"http://127.0.0.1:{stack.port}/api/v1/",
        trust_env=False,
        headers={"Origin": "http://127.0.0.1:5173"},
        timeout=10,
    ) as client:
        child = dict(
            username="local_child",
            real_name="Child",
            phone="13900000001",
            captcha_id=str(uuid4()),
            captcha_code="A2BCD",
        )
        assert client.post("admin-users", json=child).status_code == 401
        login(client, stack.password)
        image = client.post("registration-captchas")
        assert image.status_code == 201
        child["captcha_id"] = image.json()["data"]["captcha_id"]
        assert client.post("admin-users", json=child).status_code == 201
        assert (
            stack.sql(
                "SELECT COUNT(*) FROM admin_users u JOIN admin_users c ON "
                "u.created_by=c.id WHERE c.username='zyx_admin'"
            )
            == "1"
        )
        assert (
            client.patch(
                "admin-users/me/password",
                json={
                    "current_password": stack.password,
                    "new_password": newer,
                },
            ).status_code
            == 204
        )
        before = stack.accounts()
        stack.local("down").check_returncode()
        stack.local().check_returncode()
        assert before == stack.accounts()
        login(client, stack.password, 401)
        login(client, newer)
    stack.sql("UPDATE admin_users SET status=0")
    stack.secret.write_text(stack.password)
    before = stack.accounts()
    stack.local().check_returncode()
    assert before == stack.accounts()
    stack.sql(
        "UPDATE admin_users SET username='other_user', phone='13900000002' "
        "WHERE username='zyx_admin'"
    )
    assert (
        stack.sql(
            "SELECT COUNT(*) FROM admin_users WHERE username='zyx_admin' "
            "OR phone='13900000000' OR status=1"
        )
        == "0"
    )
    before = stack.accounts()
    stack.local().check_returncode()
    denied = stack.local("init-admin")
    assert denied.returncode != 0 and "not empty" in denied.stdout.lower()
    assert before == stack.accounts()


def test_concurrent_first_start(stack):
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: stack.local(), range(2)))
    assert any(r.returncode == 0 for r in results)
    for r in results:
        if r.returncode:
            assert "already in progress" in r.stdout
    stack.check_first()
    assert stack.writes() == "1\t0\t0"


def test_interrupted_and_existing_database(stack):
    stack.secret.write_text(stack.weak, encoding="utf-8")
    failed = stack.local()
    assert failed.returncode != 0 and "password" in failed.stdout.lower()
    assert not stack.sql("SHOW TABLES")
    assert not stack.dc("ps", "--status", "running", "-q", "api")
    stack.dc("logs", "--no-color")
    stack.secret.write_text(stack.password)
    # An interrupted migration left a table without any Alembic revision.
    stack.sql("CREATE TABLE sentinel (id INT PRIMARY KEY); INSERT INTO sentinel VALUES (47)")
    assert stack.local().returncode != 0
    assert stack.sql("SHOW TABLES") == "sentinel"
    assert stack.sql("SELECT id FROM sentinel") == "47"
    stack.sql("DROP TABLE sentinel")
    stack.dc("run", "--rm", "--no-deps", "-T", "api", "alembic", "upgrade", "20261217_01")
    outdated = stack.local()
    assert "migrate" in outdated.stdout.lower()
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261217_01"
    assert not stack.accounts()
    stack.local("migrate").check_returncode()
    existing = stack.local()
    assert "init-admin" in existing.stdout
    assert not stack.accounts()
    # A restart alone cannot repair an empty account table.
    assert "init-admin" in stack.local().stdout
    assert not stack.accounts()
    stack.secret.unlink()
    completed = stack.local("init-admin", prompt=stack.password)
    assert completed.returncode == 0 and "masked-input-requested" in completed.stdout
    stack.local().check_returncode()
    stack.check_first()


def test_first_insert_rollback_needs_confirmation(stack):
    # Only the disposable API gets this fault. Fail after INSERT but before commit.
    fault = stack.backend / "app/interrupt-first-insert"
    fault.touch()
    with (stack.backend / "app/main.py").open("a", encoding="utf-8") as f:
        f.write("""
from sqlalchemy import event, Engine
from pathlib import Path

@event.listens_for(Engine, 'after_cursor_execute')
def interrupt_first_insert(conn, cursor, statement, parameters, context, many):
    if (statement.lower().replace(chr(96), '').lstrip().startswith('insert into admin_users')
            and Path(__file__).with_name('interrupt-first-insert').exists()):
        raise RuntimeError('isolated failure after first INSERT')
""")
    failed = stack.local()
    assert failed.returncode != 0
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261218_03"
    assert not stack.accounts()
    assert int(stack.writes().split()[0]) >= 1
    with httpx.Client(trust_env=False, timeout=3) as client:
        try:
            live = client.get(f"http://127.0.0.1:{stack.port}/api/v1/health/live")
        except httpx.TransportError:
            pass
        else:
            assert live.status_code >= 500
    fault.unlink()
    assert "init-admin" in stack.local().stdout
    assert not stack.accounts()
    stack.local("init-admin").check_returncode()
    stack.local().check_returncode()
    stack.check_first()
