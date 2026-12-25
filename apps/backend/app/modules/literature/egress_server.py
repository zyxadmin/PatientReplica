"""Dedicated Compose entry point. No TCP listener, account, store or queue access."""

import asyncio
import os
import stat
import sys
import time
from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.literature import egress_policy
from app.modules.literature import egress_protocol as ipc
from app.modules.literature.destination import resolve
from app.modules.literature.gateway import LiteratureGateway, timed_out


async def _execute(gateway: LiteratureGateway, cmd: ipc.Command) -> bytes:
    if cmd.operation == "ready":
        return b"O"
    dest = cmd.endpoint()
    if cmd.operation == "validate":
        await resolve(dest, gateway.settings)
        return b"O"
    target = gateway.target(dest, cmd.params)
    body = await gateway.fetch(dest, cmd.deadline - time.monotonic(), target)
    return b"J" + body


async def _reply(reader: asyncio.StreamReader, gateway: LiteratureGateway) -> bytes:
    try:
        cmd = ipc.decode_command(await ipc.receive(reader, ipc.MAX_COMMAND), gateway.settings)
        remaining = cmd.deadline - time.monotonic()
        if remaining <= 0:
            raise timed_out()
        async with asyncio.timeout(remaining):
            # The client keeps its write side open until it has the response.
            job = asyncio.create_task(_execute(gateway, cmd))
            closed = asyncio.create_task(reader.read(1))
            try:
                done, _ = await asyncio.wait([job, closed], return_when=asyncio.FIRST_COMPLETED)
                if closed in done:
                    raise ipc.disabled()
                return job.result()
            finally:
                job.cancel()
                closed.cancel()
                await asyncio.gather(job, closed, return_exceptions=True)
    except TimeoutError:
        return ipc.error_body(timed_out())
    except ApplicationError as exc:
        return ipc.error_body(exc)


def _lock_socket(path: Path) -> int:
    if sys.platform != "linux":
        raise RuntimeError
    import fcntl

    parent = path.parent
    if (
        not parent.is_mount()
        or parent.is_symlink()
        or parent.stat().st_uid != ipc.UID
        or stat.S_IMODE(parent.stat().st_mode) != 0o700
    ):
        raise RuntimeError
    lock = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if path.is_socket() and not path.is_symlink():
        if path.lstat().st_uid != ipc.UID:
            raise RuntimeError
        path.unlink()
    elif path.exists() or path.is_symlink():
        raise RuntimeError
    return lock


async def serve(settings: Settings) -> None:
    if sys.platform != "linux":
        raise RuntimeError
    path = Path(ipc.SOCKET)
    lock = _lock_socket(path)
    gateway = LiteratureGateway(settings)
    slots = asyncio.Semaphore(16)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if slots.locked():
                return
            ipc.check_peer(writer)
            async with slots, asyncio.timeout(21):
                data = await _reply(reader, gateway)
                await ipc.send(writer, data)
        except Exception:
            # No traceback, request data or server error body on this channel.
            pass
        finally:
            writer.close()

    try:
        async with await asyncio.start_unix_server(handle, path, backlog=16) as server:
            os.chmod(path, 0o600)
            await server.serve_forever()
    finally:
        await gateway.close()
        os.close(lock)


def main() -> None:
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["health"]:
            egress_policy.drop_privileges()
            settings = Settings(literature_egress_socket=ipc.SOCKET)
            asyncio.run(ipc.call(settings, "ready", 3))
            return
        settings = Settings()
        if sys.argv[1:] or settings.literature_egress_socket is not None:
            raise RuntimeError
        egress_policy.install(settings)
        asyncio.run(serve(settings.model_copy(update={"literature_egress_verified": True})))
    except Exception:
        sys.exit("SOURCE_EGRESS_DISABLED: local isolation unavailable")


if __name__ == "__main__":
    main()
