"""Child process only. Interrupt signed admission just after the real MySQL commit."""

import asyncio
import os
import secrets
from pathlib import Path
from types import SimpleNamespace

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import event, text

from app.core.config import Settings
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.main import create_app
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import KeyRing


async def main(sample):
    origin = "https://admin.example.test"
    root = Path(os.environ["ODS_STORAGE_ROOT"])
    assert root == Path.cwd().parent / "private"
    cfg = Settings(
        _env_file=None,
        trusted_origins=(origin,),
        redis_url="redis://:unused@127.0.0.1:1/0",
        captcha_secret=secrets.token_hex(32),
        rate_limit_secret=secrets.token_hex(32),
    )
    assert cfg.app_env == "test" and cfg.mysql_host == "127.0.0.1"
    assert cfg.mysql_database.startswith("test_") and cfg.ods_dispatch_enabled
    engine = create_engine(cfg)
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT DATABASE()")) == cfg.mysql_database
    inserting = False

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def statement(conn, cursor, sql, *args):
        nonlocal inserting
        if "insert into raw_import_task" in sql.lower():
            inserting = True

    dialect = engine.sync_engine.dialect
    commit = dialect.do_commit

    def exit_on_commit(conn):
        commit(conn)
        if inserting:
            os._exit(74)

    dialect.do_commit = exit_on_commit
    app = create_app(cfg)
    app.state.settings = cfg
    sessions = app.state.sessions = session_factory(engine)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = KeyRing(
        "test", key, {"test": key.public_key()}, "test", "admin", secrets.token_bytes(32)
    )
    app.state.auth = Authentication(cfg, keys, sessions, None, "", asyncio.Semaphore(1))
    app.state.operation_publisher = SimpleNamespace(submit=lambda event: None)
    token, user = keys.issue(1, 1)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin) as client:
        await client.post(
            "/api/v1/ods/import-batches",
            headers={
                "Origin": origin,
                "Cookie": f"__Host-pr_session={token}",
                "X-CSRF-Token": keys.csrf(user),
                "Idempotency-Key": "sample-1",
            },
            data={"institution_id": "1"},
            files=[("files", ("private-marker.xlsx", sample))],
        )


if __name__ == "__main__":
    asyncio.run(main(Path("sample.xlsx").read_bytes()))
