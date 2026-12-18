"""Opt-in black-box checks for an isolated checkout and local Docker Desktop only."""

import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from argon2 import PasswordHasher

from app.core.security import generate_initial_password, hash_password, validate_new_password

ROOT = Path(__file__).resolve().parents[4]
FLAG = "PR_TEST_QUICKSTART"
pytestmark = pytest.mark.skipif(os.getenv(FLAG) != "1", reason="disposable quickstart projects")
SERVICES = {"mysql", "redis", "rabbitmq", "api", "worker", "operation-log-worker", "web"}
ACCOUNT = "SELECT id,username,status,password_version,password_hash FROM admin_users ORDER BY id"
SEEN = set()


def clean_copy(folder):
    """Only repository candidates, including the currently untracked implementation."""
    files = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-co",
                "-z",
                "--exclude-standard",
                "--",
                "compose.yaml",
                ".dockerignore",
                "apps/admin-web",
                "apps/backend",
                "deploy",
                "packages/contracts",
                "README.md",
            ],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    for name in filter(None, files):
        src = ROOT / name
        if src.name.startswith(".env") and src.name != ".env.example":
            pytest.fail("unexpected environment file in source inventory")
        assert not src.is_symlink() and src.resolve().is_relative_to(ROOT.resolve())
        assert not set(src.parts) & {".venv", ".cache", ".uv-cache", "node_modules", "dist"}
        dst = folder / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    if not (folder / "compose.yaml").is_file():
        # Never let Compose search a parent directory for a different project.
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yaml", "config", "--quiet"],
            cwd=folder,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode and b"compose.yaml" in result.stderr
        pytest.fail("missing root compose.yaml in checkout")


class Stack:
    def __init__(self, folder):
        self.path = folder
        self.project = "pr-quick-" + secrets.token_hex(10)
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("PR_", "COMPOSE_", "MYSQL_", "VITE_", "DOCKER_"))
        }
        self.env.update(
            COMPOSE_PROJECT_NAME=self.project, DOCKER_CONTEXT="desktop-linux", COMPOSE_ANSI="never"
        )
        self.origin = "http://localhost:8080"
        self.transcript = []
        self.images = set()

    def run(self, *args, check=True, timeout=180, data=None):
        result = subprocess.run(
            ["docker", *args],
            cwd=self.path,
            env=self.env,
            input=data,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
        )
        if check and result.returncode:
            pytest.fail(f"docker {args[:3]} exited {result.returncode}; project {self.project}")
        return result

    def docker(self, *args):
        return self.run(*args).stdout.strip()

    def dc(self, *args, **options):
        result = self.run("compose", *args, **options)
        self.transcript.extend([result.stdout, result.stderr])
        return result.stdout.strip()

    def check_isolated(self):
        pipe = self.docker(
            "context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}"
        )
        assert pipe == "npipe:////./pipe/dockerDesktopLinuxEngine"
        self.assert_removed()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 8080))
        model = json.loads(self.dc("--profile", "*", "config", "--format", "json"))
        assert model["name"] == self.project
        for section in ("volumes", "networks"):
            for spec in model.get(section, {}).values():
                assert spec["name"].startswith(self.project + "_")
                assert not spec.get("external") and not spec.get("driver_opts")
        services = model["services"]
        assert SERVICES | {"first-password"} <= services.keys()
        published = []
        for name, service in services.items():
            assert "container_name" not in service
            assert not service.get("privileged") and service.get("network_mode") != "host"
            for mount in service.get("volumes", []):
                assert mount["type"] in {"volume", "tmpfs"}
            for port in service.get("ports", []):
                published.append((name, port.get("host_ip"), str(port.get("published"))))
            if service.get("build"):
                image = service.get("image", f"{self.project}-{name}")
                assert self.project in image
                assert not self.docker("image", "ls", "-q", image)
                self.images.add(image)
        assert published == [("web", "127.0.0.1", "8080")]
        assert services["first-password"].get("profiles")
        assert services["first-password"].get("logging", {}).get("driver") == "none"
        private = [
            m["source"]
            for m in services["first-password"]["volumes"]
            if m["target"] == "/run/claim" and m["type"] == "volume"
        ]
        assert len(private) == 1
        for name in SERVICES:
            assert all(m.get("source") != private[0] for m in services[name].get("volumes", []))
        self.dc("config", "--quiet")

    def assert_removed(self):
        label = "label=com.docker.compose.project=" + self.project
        for kind in ("container", "network", "volume"):
            flags = "-aq" if kind == "container" else "-q"
            assert not self.docker(kind, "ls", flags, "--filter", label)

    def cleanup(self):
        self.dc("--profile", "*", "down", "--volumes", "--remove-orphans", "--timeout", "5")
        self.assert_removed()
        for image in self.images:
            if self.docker("image", "ls", "-q", image):
                self.docker("image", "rm", image)

    def up(self):
        self.dc("up", "-d", "--build", timeout=1200)
        deadline = time.monotonic() + 160
        while time.monotonic() < deadline:
            rows = self.dc("ps", "--format", "json").splitlines()
            ready = {
                row["Service"]
                for row in map(json.loads, rows)
                if row["State"] == "running" and row["Health"] == "healthy"
            }
            if SERVICES <= ready:
                return
            time.sleep(2)
        pytest.fail(f"services not healthy: {SERVICES - ready}")

    def sql(self, query):
        cid = self.dc("ps", "-q", "mysql")
        assert (
            cid
            and self.docker(
                "inspect", "-f", '{{index .Config.Labels "com.docker.compose.project"}}', cid
            )
            == self.project
        )
        return self.run(
            "exec",
            "-i",
            cid,
            "sh",
            "-ec",
            'export MYSQL_PWD="$(cat "$MYSQL_ROOT_PASSWORD_FILE")"; '
            "exec mysql -uroot --protocol=socket -NB patient_replica_dev",
            data=query,
        ).stdout.strip()

    def claim(self):
        result = self.run("compose", "run", "--rm", "--no-deps", "first-password", check=False)
        self.transcript.append(result.stderr)
        if result.returncode:
            self.transcript.append(result.stdout)
            if result.stdout.strip() or "FIRST_PASSWORD_UNAVAILABLE" not in result.stderr:
                pytest.fail("expected explicit refusal without credential output")
            return None
        return result.stdout.rstrip("\r\n")

    def capture(self):
        self.dc("logs", "--no-color")
        for cid in self.dc("ps", "-a", "-q").splitlines():
            self.transcript.append(self.docker("inspect", cid))
            self.transcript.append(
                self.docker("top", cid, "-eo", "pid,args")
                if self.docker("inspect", "-f", "{{.State.Running}}", cid) == "true"
                else ""
            )
        for image in self.images:
            self.transcript.append(self.docker("image", "inspect", image))
            self.transcript.append(self.docker("history", "--no-trunc", image))

    def check_secret(self, password):
        self.capture()
        # Same private volume as the CLI, without executing the password command again.
        probe = """
import sys, json
from pathlib import Path
p = sys.stdin.buffer.read()
root = Path('/run/claim')
mounts = Path('/proc/self/mountinfo').read_text().splitlines()
assert any(row.split()[4] == str(root) for row in mounts)
assert p
for f in root.rglob('*'):
    if f.is_file():
        data = f.read_bytes()
        if p in data or json.dumps(p.decode())[1:-1].encode() in data:
            sys.exit(1)
print('checked')
"""
        result = self.run(
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "python",
            "first-password",
            "-c",
            probe,
            data=password,
        )
        if result.stdout.strip() != "checked":
            pytest.fail("private credential volume was not inspected")
        if any(
            password in value or json.dumps(password)[1:-1] in value for value in self.transcript
        ):
            pytest.fail("credential visible outside successful claim")
        if any(password.encode() in f.read_bytes() for f in self.path.rglob("*") if f.is_file()):
            pytest.fail("credential copied to checkout")


@pytest.fixture
def stack(tmp_path):
    clean_copy(tmp_path)
    instance = Stack(tmp_path)
    instance.check_isolated()
    try:
        yield instance
    finally:
        instance.cleanup()


def receipt(stack):
    row = stack.sql(ACCOUNT)
    assert row.count("\n") == 0
    ident, name, status, version, encoded = row.split("\t")
    assert (name, status, version) == ("zyx_admin", "1", "1")
    assert encoded.startswith("$argon2id$")
    return ident, encoded


def check_password(password, encoded):
    if not password:
        pytest.fail("claim failed")
    fingerprint = hashlib.sha256(password.encode()).digest()
    if fingerprint in SEEN:
        pytest.fail("independent installations reused an initial password")
    SEEN.add(fingerprint)
    try:
        validate_new_password(password)
        PasswordHasher().verify(encoded, password)
    except Exception:
        pytest.fail("claimed password does not satisfy policy or match DB", pytrace=False)


def test_clean_install_and_recreation(stack):
    stack.up()
    ident, encoded = receipt(stack)
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261218_03"
    with httpx.Client(base_url=stack.origin, trust_env=False, timeout=15) as client:
        for route in ["/login", "/health", "/operation-logs"]:
            page = client.get(route)
            assert page.status_code == 200 and '<div id="app">' in page.text
        assert client.get("/api/v1/health/ready").json()["data"]["database"] == "ok"
        assert client.get("/api/v1/sessions/current").status_code == 401
        captcha = "/api/v1/login-captchas"
        assert client.post(captcha, headers={"Origin": "https://example.org"}).status_code == 403
        image = client.post(captcha, headers={"Origin": stack.origin})
        assert image.status_code == 201 and image.json()["data"]["image_base64"]
    stack.capture()
    stack.dc("down")
    stack.up()
    assert receipt(stack) == (ident, encoded)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: stack.claim(), range(2)))
    winners = [p for p in attempts if p is not None]
    if len(winners) != 1:
        pytest.fail("expected exactly one successful password claim")
    password = winners.pop()
    check_password(password, encoded)
    deny_claim(stack)
    stack.check_secret(password)
    changed = hash_password(generate_initial_password())
    stack.sql(f"UPDATE admin_users SET status=0, password_version=2, password_hash='{changed}'")
    assert stack.sql(ACCOUNT) == f"{ident}\tzyx_admin\t0\t2\t{changed}"
    stack.dc("down")
    stack.up()
    assert stack.sql(ACCOUNT) == f"{ident}\tzyx_admin\t0\t2\t{changed}"
    deny_claim(stack)
    stack.sql("UPDATE admin_users SET username='renamed_admin'")
    before = stack.sql(ACCOUNT)
    stack.dc("down")
    stack.up()
    assert stack.sql(ACCOUNT) == before
    deny_claim(stack)
    stack.check_secret(password)


def test_browser_login_and_log(stack):
    # Only this copy has a fixed challenge. No API mocks, storage injection or login bypass.
    with (stack.path / "apps/backend/app/modules/auth/captcha.py").open("a", encoding="utf8") as f:
        f.write("\ndef generate_code():\n    return 'A2BCD'\n")
    stack.up()
    ident, encoded = receipt(stack)
    password = stack.claim()
    check_password(password, encoded)
    result = subprocess.run(
        ["node", str(ROOT / "deploy/tests/quickstart-browser.mjs"), stack.origin],
        cwd=ROOT / "apps/admin-web",
        input=password,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=120,
        env={**stack.env, "DEBUG": "", "PWDEBUG": ""},
    )
    if result.returncode:
        pytest.fail("isolated Edge login or reload failed; browser output suppressed")
    report = json.loads(result.stdout)
    assert report["id"] == ident
    request = report["request"]
    assert len(request) == 32 and all(c in "0123456789abcdef" for c in request)
    query = (
        "SELECT COUNT(*) FROM operation_logs WHERE action='auth.login' "
        f"AND success=1 AND operator_id={int(ident)} AND request_id='{request}'"
    )
    assert stack.sql(query) == "1"
    stack.check_secret(password)
    stack.dc("down")
    stack.up()
    assert receipt(stack) == (ident, encoded)
    assert stack.sql(query) == "1"
    deny_claim(stack)
    stack.check_secret(password)


def deny_claim(stack):
    if stack.claim() is not None:
        pytest.fail("unexpected password release")


def refused_start(stack):
    return stack.run("compose", "up", "-d", "--build", timeout=1200, check=False)


def expect_refusal(stack, reason, result=None):
    if result is None:
        result = refused_start(stack)
    stack.transcript.extend([result.stdout, result.stderr])
    assert result.returncode != 0
    if reason not in stack.dc("logs", "--no-color"):
        pytest.fail(f"expected startup refusal {reason}")
    running = stack.dc("ps", "--status", "running", "--services").splitlines()
    assert "web" not in running and "api" not in running
    deny_claim(stack)


def schema(stack):
    names = stack.sql("SHOW TABLES").splitlines()
    return {name: stack.sql(f"SHOW CREATE TABLE `{name}`") for name in names}


def test_existing_database_never_upgraded(stack):
    stack.up()
    password = stack.claim()
    check_password(password, receipt(stack)[1])
    before = stack.sql(ACCOUNT)
    # Only the disposable, freshly created database. Stop writers before applying the
    # real downgrade, which checks all six ODS tables are empty before removing them.
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261218_03"
    stack.dc("stop", "web", "api", "worker", "operation-log-worker")
    stack.dc(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--entrypoint",
        "python",
        "api",
        "-c",
        "from app.quickstart import database; from app.modules.admin_users.bootstrap "
        "import require_local; import os; require_local(database()); "
        "os.execlp('alembic','alembic','downgrade','20261218_02')",
    )
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261218_02"
    old = schema(stack)
    assert "raw_import_batch" not in old and "medical_institution" in old
    assert stack.sql(ACCOUNT) == before
    stack.dc("down")
    expect_refusal(stack, "QUICKSTART_OUTDATED")
    assert stack.sql("SELECT version_num FROM alembic_version") == "20261218_02"
    assert stack.sql(ACCOUNT) == before
    assert schema(stack) == old
    stack.check_secret(password)


def test_empty_accounts_and_unknown_schema(stack):
    stack.up()
    password = stack.claim()
    check_password(password, receipt(stack)[1])
    stack.sql("DELETE FROM admin_users")
    stack.dc("down")
    expect_refusal(stack, "QUICKSTART_NO_ADMIN")
    assert stack.sql("SELECT COUNT(*) FROM admin_users") == "0"
    stack.sql(
        "RENAME TABLE alembic_version TO previous_version; "
        "CREATE TABLE sentinel (v INT PRIMARY KEY); INSERT INTO sentinel VALUES (73)"
    )
    old = schema(stack)
    stack.dc("down")
    expect_refusal(stack, "QUICKSTART_UNKNOWN")
    assert schema(stack) == old
    assert stack.sql("SELECT v FROM sentinel") == "73"
    assert stack.sql("SELECT COUNT(*) FROM admin_users") == "0"
    stack.check_secret(password)


def test_interrupted_first_insert_never_issues_password(stack):
    # Hold the actual INSERT open while an independent reader and the CLI observe the DB.
    target = stack.path / "apps/backend/app/modules/admin_users/bootstrap.py"
    with target.open("a", encoding="utf8") as f:
        f.write("""
import time
from sqlalchemy import event
from sqlalchemy.engine import Engine

@event.listens_for(Engine, "after_cursor_execute")
def abort_first_insert(conn, cursor, statement, parameters, context, many):
    if statement.lower().replace(chr(96), "").lstrip().startswith("insert into admin_users"):
        Path("/tmp/inserted").touch()
        for _ in range(240):
            if Path("/tmp/rollback").exists():
                print("quickstart-test-rollback", flush=True)
                raise RuntimeError("synthetic failure")
            time.sleep(0.5)
        raise RuntimeError("unobserved insert")
""")
    with ThreadPoolExecutor(max_workers=1) as pool:
        starting = pool.submit(refused_start, stack)
        deadline = time.monotonic() + 1180
        while not starting.done() and time.monotonic() < deadline:
            marker = stack.run(
                "compose", "exec", "-T", "api", "test", "-f", "/tmp/inserted", check=False
            )
            if not marker.returncode:
                break
            time.sleep(1)
        else:
            pytest.fail("did not reach post-INSERT/pre-commit barrier")
        try:
            assert stack.sql("SELECT COUNT(*) FROM admin_users") == "0"
            deny_claim(stack)
        finally:
            stack.dc("exec", "-T", "api", "touch", "/tmp/rollback")
        expect_refusal(stack, "quickstart-test-rollback", starting.result())
    assert stack.sql("SELECT COUNT(*) FROM admin_users") == "0"
    shutil.copyfile(ROOT / target.relative_to(stack.path), target)
    stack.dc("down")
    expect_refusal(stack, "QUICKSTART_NO_ADMIN")
    assert stack.sql("SELECT COUNT(*) FROM admin_users") == "0"


def test_credential_mismatch_stops_before_serving(stack):
    stack.up()
    before = stack.sql(ACCOUNT)
    # Invalidate only this isolated application's DB credential, leaving the root probe valid.
    stack.sql("ALTER USER 'patient_replica_app'@'%' IDENTIFIED BY RANDOM PASSWORD")
    stack.dc("down")
    expect_refusal(stack, "QUICKSTART_DATABASE")
    assert stack.sql(ACCOUNT) == before
