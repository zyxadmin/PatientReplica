"""Host-side ODS processes, no developer .env, no access to a pre-existing service."""

import asyncio
import hashlib
import json
import os
import secrets
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx
import pytest
from amqp.exceptions import NotFound
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric import rsa
from kombu import Connection
from ods_launch import LIMIT, ROOT, check_endpoint
from ods_launch_http import (
    INSTITUTION,
    boundary,
    client_for,
    readback,
    sample,
    sign_in,
    upload,
    wait_for,
)
from sqlalchemy import text

from app.core.security import generate_initial_password, hash_password
from app.db.mysql import create_engine
from tests.integration.captcha.conftest import instance as instance
from tests.integration.conftest import free_port
from tests.integration.ods.conftest import migrate as migrate
from tests.integration.ods.ods_broker import rabbit as rabbit

pytestmark = pytest.mark.skipif(
    os.getenv("PR_TEST_ODS_LAUNCH") != "host", reason="isolated host processes"
)
ORIGIN = "http://127.0.0.1:5173"
# Bind inside the child. Do not resolve or reuse a developer's listener on port 8000.
SERVER = """
import socket, uvicorn
from pathlib import Path
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    Path('port.tmp').write_text(str(sock.getsockname()[1]))
    Path('port.tmp').rename('port')
    config = uvicorn.Config('app.main:app', proxy_headers=False)
    uvicorn.Server(config).run(sockets=[sock])
"""


def settings(mysql, broker):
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
            "MYSQL_HOST",
            "MYSQL_PORT",
            "MYSQL_DATABASE",
            "MYSQL_USER",
            "MYSQL_PASSWORD",
            "MYSQL_SERVER_PUBLIC_KEY",
        }
    }
    cfg = mysql.settings
    assert env["MYSQL_DATABASE"] == env["MYSQL_USER"] == cfg.mysql_database
    assert cfg.mysql_database.startswith("test_") and env["MYSQL_HOST"] == "127.0.0.1"
    assert int(env["MYSQL_PORT"]) == cfg.mysql_port
    return env | dict(
        APP_ENV="development",
        PYTHONUTF8="1",
        PYTHONPATH=sysconfig.get_path("purelib"),
        PR_BROKER_HOST="127.0.0.1",
        PR_BROKER_PASSWORD=broker.password,
        PR_BROKER_PORT=broker.port,
    )


def signing(folder, redis):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private, public = folder / "dev.key", folder / "dev.pub"
    private.write_bytes(
        key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8, pem.NoEncryption())
    )
    public.write_bytes(
        key.public_key().public_bytes(pem.Encoding.PEM, pem.PublicFormat.SubjectPublicKeyInfo)
    )
    return dict(
        REDIS_URL=redis.url,
        TRUSTED_ORIGINS=json.dumps([ORIGIN]),
        CAPTCHA_SECRET=secrets.token_hex(32),
        RATE_LIMIT_SECRET=secrets.token_hex(32),
        CSRF_SECRET=secrets.token_hex(32),
        JWT_ACTIVE_KID="dev",
        JWT_PRIVATE_KEY_PATH=str(private),
        JWT_PUBLIC_KEYS=json.dumps({"dev": str(public)}),
        JWT_ISSUER="local",
        JWT_AUDIENCE="admin",
    )


@contextmanager
def process(work, env, *args, output=subprocess.DEVNULL, node=False):
    # Avoid killing only the Windows venv redirector. All workers use solo, no child pool.
    assert not (work / ".env").exists()
    with subprocess.Popen(
        ["node", *args] if node else [sys._base_executable, "-s", "-B", *args],
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(10)


PROXY = """
import {writeFileSync} from 'node:fs'
const {createServer} = await import(process.argv[1])
const server = await createServer({
  root: process.cwd(), configFile: process.argv[2], configLoader: 'runner',
  cacheDir: './cache', optimizeDeps: { noDiscovery: true },
  server: { host:'127.0.0.1', port:Number(process.argv[3]), strictPort:true, hmr:false }
})
const rules = server.config.server.proxy
if (Object.keys(rules).length !== 1 || rules['/api/'].target !== process.env.ADMIN_API_TARGET)
  throw Error('Unexpected proxy destination')
await server.listen()
writeFileSync('listening', '1')
"""


def proxy(stack, folder, api):
    folder = folder / "proxy"
    folder.mkdir()
    web = ROOT / "apps/admin-web"
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "USERPROFILE", "COMSPEC", "PATHEXT"}
    }
    env["ADMIN_API_TARGET"] = api
    port = free_port()
    proc = stack.enter_context(
        process(
            folder,
            env,
            "--input-type=module",
            "-e",
            PROXY,
            (web / "node_modules/vite/dist/node/index.js").as_uri(),
            str(web / "vite.config.ts"),
            str(port),
            node=True,
        )
    )
    wait_for(lambda: proc.poll() is not None or (folder / "listening").exists(), True, 30)
    assert proc.poll() is None
    return stack.enter_context(client_for(f"http://127.0.0.1:{port}", ORIGIN))


def sql(mysql, query, **params):
    async def run():
        engine = create_engine(mysql.settings)
        try:
            async with engine.begin() as db:
                assert await db.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
                result = await db.execute(text(query), params)
                if result.returns_rows:
                    return result.scalar_one()
        finally:
            await engine.dispose()

    return asyncio.run(run())


def subscribed(broker):
    with Connection(broker.url, connect_timeout=3) as connection:
        try:
            with connection.channel() as channel:
                return all(
                    channel.queue_declare(queue=q, passive=True).consumer_count == 1
                    for q in ("operation_logs", "ods_imports")
                )
        except NotFound:
            return False


@pytest.fixture
def private_dir(tmp_path):
    with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
        yield Path(folder)


def healthy_scan(log):
    # The scanner writes one JSON event per line. Ignore the unfinished tail.
    for line in reversed(log.read_bytes().split(b"\n")[:-1]):
        record = json.loads(line)
        if record.get("event") in ("ods_recovery_scan", "ods_recovery_scan_failed"):
            return record["event"] == "ods_recovery_scan" and record.get("healthy") is True
    return False


def test_scan_evidence(tmp_path):
    log = tmp_path / "scanner.log"
    failure = b'{"event":"ods_recovery_scan_failed"}\n'
    success = b'{"event":"ods_recovery_scan","checked":0,"healthy":true}\n'
    for rejected in (
        failure * 2,
        success[:-1],
        success + failure,
        b'{"event":"ods_recovery_scan","healthy":false}\n',
        b'{"event":"ods_recovery_scan","healthy":"true"}\n',
    ):
        log.write_bytes(rejected)
        assert not healthy_scan(log)
    log.write_bytes(failure + success)
    assert healthy_scan(log)


def test_host_launch(private_dir, mysql, migrate, instance, rabbit):
    tmp_path = private_dir
    check_endpoint()
    migrate("upgrade", "head")
    assert sql(mysql, "SELECT version_num FROM alembic_version") == "20261222_02"
    password = generate_initial_password()
    sql(
        mysql,
        """INSERT INTO admin_users
        (id,username,real_name,phone,is_admin,password_hash,created_at,updated_at,password_updated_at)
        VALUES (1,'zyx_admin','Demo','13900000001',1,:hashed,NOW(),NOW(),NOW())""",
        hashed=hash_password(password),
    )
    sql(mysql, INSTITUTION)
    work, originals = tmp_path.parent / "migration", tmp_path / "originals"
    with (work / "app/modules/auth/captcha.py").open("a", encoding="utf8") as f:
        f.write("\ndef generate_code():\n    return 'A2BCD'\n")
    shared = settings(mysql, rabbit)
    writer = shared | dict(ODS_STORAGE_ROOT=str(originals))
    dispatch = dict(ODS_DISPATCH_ENABLED="true")
    api = writer | signing(tmp_path, instance) | dispatch | dict(ODS_MAX_UPLOAD_BYTES=str(LIMIT))
    schema = json.loads((ROOT / "packages/contracts/admin-api/openapi.json").read_bytes())

    def snapshot():
        return tuple(
            sql(mysql, "SELECT COUNT(*) FROM " + table)
            for table in ("raw_import_batch", "raw_file", "raw_import_task", "raw_data_record")
        )

    with ExitStack() as stack:
        children = [stack.enter_context(process(work, api, "-c", SERVER))]
        port = work / "port"
        wait_for(port.exists, True, 15)
        url = "http://127.0.0.1:" + str(int(port.read_text()))
        client = stack.enter_context(client_for(url, ORIGIN))

        def ready():
            assert children[0].poll() is None
            try:
                return client.get("health/live").status_code
            except httpx.ConnectError:
                return None

        wait_for(ready, 200, 45)
        assert client.get(url + "/openapi.json").json() == schema
        for name, module, env in (
            ("operation_logs", "app.modules.operation_logs.consumer", shared),
            ("ods_imports", "app.workers.celery_app", writer),
        ):
            children.append(
                stack.enter_context(
                    process(
                        work,
                        env,
                        "-m",
                        "celery",
                        "-A",
                        module + ":app",
                        "worker",
                        "-Q",
                        name,
                        "-n",
                        name + "@localhost",
                        "--pool=solo",
                        "--concurrency=1",
                    )
                )
            )
        log = tmp_path / "scanner.log"
        output = stack.enter_context(log.open("wb"))
        children.append(
            stack.enter_context(
                process(work, shared | dispatch, "-m", "app.modules.ods.recovery", output=output)
            )
        )
        wait_for(lambda: healthy_scan(log), True, 45)
        wait_for(lambda: subscribed(rabbit), True, 45)
        client = proxy(stack, tmp_path, url)
        sign_in(client, password)
        missing = upload(client, sample())
        assert missing.status_code == 503 and missing.json()["code"] == "ODS_STORAGE_UNAVAILABLE"
        assert not originals.exists() and snapshot() == (0, 0, 0, 0)
        originals.mkdir(mode=0o700)
        source, entry = boundary(client, tmp_path, lambda: (snapshot(), list(originals.iterdir())))
        assert all(child.poll() is None for child in children)
        readback(client, entry)
        assert snapshot() == (1, 1, 1, 71)
        (saved,) = originals.iterdir()
        assert saved.name == sql(mysql, "SELECT file_path FROM raw_file")
        with saved.open("rb") as a, source.open("rb") as b:
            assert (
                hashlib.file_digest(a, "sha256").digest()
                == hashlib.file_digest(b, "sha256").digest()
            )
        for action in ("auth.login", "ods.create_import_batch"):
            wait_for(
                lambda action=action: sql(
                    mysql,
                    "SELECT COUNT(*) FROM operation_logs WHERE action=:action AND success=1",
                    action=action,
                ),
                1,
            )
        assert all(child.poll() is None for child in children)
        assert healthy_scan(log)
