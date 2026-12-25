"""Explicit Linux-only entry points for the isolated root Compose project."""

import asyncio
import hashlib
import os
import secrets
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text

from app.core.config import PROTECTED_NETWORKS, Settings
from app.core.security import generate_initial_password, hash_password, verify_password
from app.db.mysql import create_engine
from app.local_setup import MissingOriginals, database_state
from app.modules.literature.cursor_key import local_key

KEYS = Path("/run/keys")
DB = Path("/run/db-client")
ROOT = Path("/run/db-root")
BROKER = Path("/run/broker")
CACHE = Path("/run/cache-auth")
CLAIM = Path("/run/claim")
MYSQL = Path("/mysql")
PIN = DB / "mysql.pub"
GRANT = KEYS / "grant"
PENDING = CLAIM / "initial"
UID = 10001


class Refusal(Exception):
    """Only constants, never driver messages, are safe to print."""


@contextmanager
def locked(directory: Path) -> Iterator[None]:
    if sys.platform == "win32":
        raise Refusal("Linux container required")
    import fcntl

    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def save(file: Path, value: str, *, shared: bool = False) -> None:
    with file.open("x", encoding="ascii") as out:
        out.write(value)
        out.flush()
        os.fsync(out.fileno())
    if shared:
        file.chmod(0o444)


def seed() -> None:
    """Never replace a credential set associated with existing data."""
    if sys.platform == "win32":
        raise Refusal("Linux container required")
    directories = (KEYS, DB, ROOT, CACHE, BROKER, CLAIM)
    manifest = ROOT / "manifest"
    files = [base / "password" for base in (ROOT, DB, CACHE, BROKER)]
    files.extend(KEYS / name for name in ("captcha", "rate", "csrf", "jwt.key", "jwt.pub"))
    files.append(CACHE / "redis.conf")

    def digest() -> str:
        return hashlib.sha256(b"\0".join(p.read_bytes() for p in files)).hexdigest()

    with locked(ROOT):
        if manifest.exists():
            if digest() != manifest.read_text() or not (MYSQL / "auto.cnf").is_file():
                raise Refusal("QUICKSTART_CREDENTIALS: verify the original volumes")
            return
        if any(any(d.iterdir()) for d in (*directories, MYSQL)):
            raise Refusal("QUICKSTART_CREDENTIALS: cannot adopt existing or partial volumes")
        for d in (KEYS, DB, CLAIM):
            os.chown(d, UID, -1)
            d.chmod(0o700 if d != DB else 0o755)
        save(ROOT / "password", secrets.token_hex(32))
        for d in (DB, CACHE, BROKER):
            save(d / "password", secrets.token_hex(32), shared=True)
        save(
            CACHE / "redis.conf",
            'bind 127.0.0.1\nsave ""\nappendonly no\nrequirepass '
            + (CACHE / "password").read_text()
            + "\n",
            shared=True,
        )
        for name in ("captcha", "rate", "csrf"):
            save(KEYS / name, secrets.token_hex(32))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        save(
            KEYS / "jwt.key",
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode("ascii"),
        )
        save(
            KEYS / "jwt.pub",
            key.public_key()
            .public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            .decode("ascii"),
        )
        for item in KEYS.iterdir():
            os.chown(item, UID, -1)
        save(manifest, digest())


def database() -> Settings:
    os.environ.update(
        MYSQL_HOST="127.0.0.1",
        MYSQL_PORT="3306",
        MYSQL_DATABASE="patient_replica_dev",
        MYSQL_USER="patient_replica_app",
        MYSQL_PASSWORD=(DB / "password").read_text(),
        MYSQL_SERVER_PUBLIC_KEY=PIN.read_text(),
    )
    return Settings()


def state() -> str:
    try:
        return asyncio.run(database_state(database(), check_columns=True))
    except MissingOriginals:
        raise Refusal("ODS_STORAGE_UNAVAILABLE: restore the matching originals volume") from None
    except RuntimeError as exc:
        if str(exc).startswith(("Unknown schema.", "Incomplete schema.")):
            raise Refusal("QUICKSTART_UNKNOWN: inspect database structure") from None
        raise


def prepare() -> None:
    if sys.platform == "win32":
        raise Refusal("Linux container required")
    # Only this temporary job reads the public key from the actual MySQL data volume.
    public = (MYSQL / "public_key.pem").read_bytes().rstrip(b"\0 \r\n").decode("ascii")
    os.setgroups([])
    os.setgid(UID)
    os.setuid(UID)
    with locked(KEYS):
        fresh = not PIN.exists()
        if fresh:
            if GRANT.exists() or PENDING.exists() or (KEYS / "installed").exists():
                raise Refusal("QUICKSTART_DATABASE: missing pinned key")
            save(PIN, public)
        if PIN.read_text() != public:
            raise Refusal("QUICKSTART_DATABASE: MySQL public key changed")
        current = state()
        if current == "outdated":
            raise Refusal("QUICKSTART_OUTDATED: back up and review migrations before upgrade")
        if current == "empty":
            raise Refusal("QUICKSTART_NO_ADMIN: inspect previous initialization")
        if current == "existing" and not fresh and (KEYS / "installed").exists():
            return
        if current != "new" or not fresh:
            raise Refusal("QUICKSTART_UNKNOWN: database and credentials do not match")
        subprocess.run(["alembic", "upgrade", "head"], check=True)
        if state() != "empty":
            raise Refusal("QUICKSTART_UNKNOWN: unexpected schema after migration")
        password = generate_initial_password()
        request = uuid4().hex
        save(PENDING, password)
        save(KEYS / ("first-" + request), hash_password(password))
        save(GRANT, request)


async def matches(password: str) -> bool:
    engine = create_engine(database())
    try:
        async with engine.connect() as conn:
            encoded = await conn.scalar(
                text(
                    "SELECT password_hash FROM admin_users "
                    "WHERE username='zyx_admin' AND is_admin=1 AND status=1 AND password_version=1"
                )
            )
        return isinstance(encoded, str) and verify_password(password, encoded)
    finally:
        await engine.dispose()


def claim() -> None:
    if sys.platform == "win32":
        raise Refusal("Linux container required")
    # An independent connection can only see a committed account. Do not consume on DB errors.
    with locked(CLAIM):
        # This command runs with --no-deps, even if prepare refused the database.
        if not PENDING.is_file() or state() != "existing":
            raise Refusal("FIRST_PASSWORD_UNAVAILABLE")
        password = PENDING.read_text()
        if not asyncio.run(matches(password)):
            raise Refusal("FIRST_PASSWORD_UNAVAILABLE")
        PENDING.unlink()
        fd = os.open(CLAIM, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        print(password, flush=True)


def api() -> None:
    from contextlib import asynccontextmanager

    import uvicorn
    from fastapi import FastAPI

    from app.main import app

    # No direct outbound path or inherited pagination secret in the local launcher.
    os.environ["LITERATURE_EGRESS_VERIFIED"] = "false"
    os.environ.pop("LITERATURE_CURSOR_KEY", None)
    if "LITERATURE_PROTECTED_NETWORKS" in os.environ:
        try:
            PROTECTED_NETWORKS.validate_json(os.environ["LITERATURE_PROTECTED_NETWORKS"])
        except ValueError:
            os.environ.pop("LITERATURE_PROTECTED_NETWORKS")
            os.environ["LITERATURE_EGRESS_SOCKET"] = ""
    with locked(KEYS):
        current = state()
        request = ""
        if current == "empty" and GRANT.exists():
            request = GRANT.read_text()
            GRANT.rename(KEYS / "installed")
        elif current != "existing":
            raise Refusal("QUICKSTART_NO_ADMIN: review the database before restarting")
        if os.environ.get("LITERATURE_EGRESS_SOCKET") == "/run/literature/egress.sock":
            key = local_key(KEYS)
            if key is not None:
                os.environ["LITERATURE_CURSOR_KEY"] = key
            else:
                print("PAGINATION_UNAVAILABLE: check the matching local volumes", file=sys.stderr)
        os.environ.update(
            LOCAL_ADMIN_REQUEST=request,
            REDIS_URL=f"redis://:{(CACHE / 'password').read_text()}@127.0.0.1:6379/0",
            CAPTCHA_SECRET=(KEYS / "captcha").read_text(),
            RATE_LIMIT_SECRET=(KEYS / "rate").read_text(),
            CSRF_SECRET=(KEYS / "csrf").read_text(),
            TRUSTED_ORIGINS='["http://localhost:8080"]',
            JWT_ACTIVE_KID="local",
            JWT_PRIVATE_KEY_PATH=str(KEYS / "jwt.key"),
            JWT_PUBLIC_KEYS='{"local":"/run/keys/jwt.pub"}',
            JWT_ISSUER="patientreplica-quickstart",
            JWT_AUDIENCE="patientreplica-quickstart-admin",
        )
    original = app.router.lifespan_context

    @asynccontextmanager
    async def startup(application: FastAPI) -> AsyncIterator[None]:
        try:
            async with original(application):
                if request:
                    (KEYS / ("first-" + request)).unlink(missing_ok=True)
                yield
        finally:
            if request:
                (KEYS / ("first-" + request)).unlink(missing_ok=True)

    app.router.lifespan_context = startup
    uvicorn.run(app, host="0.0.0.0", port=8000, proxy_headers=False, access_log=False)


def service(role: str) -> None:
    os.environ["PR_BROKER_PASSWORD"] = (BROKER / "password").read_text()
    if role == "api":
        api()
        return
    if role in {"operation-log-worker", "ods-worker", "ods-recovery"}:
        database()
    if role == "ods-recovery":
        os.execl(sys.executable, sys.executable, "-m", "app.modules.ods.recovery", "--heartbeat")
    if role == "operation-log-worker":
        module, queue, concurrency = "app.modules.operation_logs.consumer", "operation_logs", "1"
    elif role == "ods-worker":
        module, queue, concurrency = "app.workers.celery_app", "ods_imports", "1"
    else:
        module, queue, concurrency = "app.workers.celery_app", "backend", "2"
    os.execlp(
        "celery",
        "celery",
        "-A",
        module + ":app",
        "worker",
        "-Q",
        queue,
        "--concurrency",
        concurrency,
        "--prefetch-multiplier=1",
        "--loglevel=INFO",
        *(["--hostname=ods@localhost"] if role == "ods-worker" else []),
    )


def main(role: str) -> None:
    os.umask(0o077)
    try:
        if os.getenv("APP_ENV") != "development" or sys.platform != "linux":
            raise Refusal("QUICKSTART_LOCAL_ONLY")
        if role == "seed":
            seed()
        elif role == "prepare":
            prepare()
        elif role == "claim":
            claim()
        elif role in {"api", "worker", "operation-log-worker", "ods-worker", "ods-recovery"}:
            service(role)
        else:
            raise Refusal("QUICKSTART_UNKNOWN_COMMAND")
    except Exception as exc:
        if role == "claim":
            sys.exit("FIRST_PASSWORD_UNAVAILABLE")
        if isinstance(exc, Refusal):
            sys.exit(str(exc))
        sys.exit(
            f"QUICKSTART_DATABASE: {role} failed ({type(exc).__name__}). Check volume credentials"
        )


if __name__ == "__main__":
    main(sys.argv[1])
