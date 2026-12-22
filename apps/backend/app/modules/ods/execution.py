"""Renew a live execution using its own session, never during stalled parsing."""

import asyncio
import hashlib
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import logger
from app.modules.ods import import_repository as repo
from app.modules.ods.model import RawFile

type Sessions = async_sessionmaker[AsyncSession]


class Progress:
    def __init__(self) -> None:
        self.lost = False
        self.at = time.monotonic()

    def tick(self) -> None:
        if self.lost:
            raise repo.LostOwnership
        self.at = time.monotonic()

    async def renew(
        self, sessions: Sessions, job: repo.Execution, interval: int, duration: timedelta
    ) -> None:
        while True:
            await asyncio.sleep(interval)
            if time.monotonic() - self.at >= 2 * interval:
                continue
            try:
                async with sessions.begin() as db:
                    await repo.owner(db, job)
                    if time.monotonic() - self.at < 2 * interval:
                        await repo.renew_locked(db, job, duration)
            except repo.LostOwnership:
                self.lost = True
                return
            except (SQLAlchemyError, OSError):
                logger.warning(
                    "ods_heartbeat_failed", extra={"fields": {"task_id": str(job.task_id)}}
                )


class DigestStream:
    def __init__(self, source: BinaryIO, tick: Callable[[], None]):
        self.source = source
        self.tick = tick

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray) -> int:
        chunk = self.source.read(len(buffer))
        size = len(chunk)
        buffer[:size] = chunk
        self.tick()
        return size


class InvalidOriginal(Exception):
    pass


@contextmanager
def original(root: Path, file: RawFile, progress: Progress) -> Iterator[BinaryIO]:
    path = root / file.file_path
    if (
        not root.is_absolute()
        or path.parent != root
        or path.is_symlink()
        or not path.is_file()
        or file.file_type != "XLSX"
    ):
        raise InvalidOriginal
    with path.open("rb") as source:
        if (
            path.stat().st_size != file.file_size
            or hashlib.file_digest(DigestStream(source, progress.tick), "sha256").hexdigest()
            != file.file_hash
        ):
            raise InvalidOriginal
        source.seek(0)
        yield source


def verify(root: Path, file: RawFile) -> None:
    with original(root, file, Progress()):
        pass
