"""Stream authenticated multipart requests to private files on the destination volume."""

import hashlib
import json
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from fastapi.concurrency import run_in_threadpool
from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header

from app.core.exceptions import ApplicationError
from app.modules.ods.schema import UploadMetadata

_XLSX_SIGNATURE = b"PK\x03\x04"


@dataclass(frozen=True, repr=False)
class Part:
    name: str
    path: Path
    digest: str
    size: int
    kind: str
    rejection: str | None


@dataclass(frozen=True, repr=False)
class Submission:
    fields: UploadMetadata
    parts: list[Part]

    def fingerprint(self) -> str:
        payload = [
            self.fields.model_dump(mode="json"),
            [(p.name, p.size, p.digest) for p in self.parts],
        ]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def unavailable() -> ApplicationError:
    return ApplicationError(503, "ODS_STORAGE_UNAVAILABLE", "原件存储暂不可用")


def _reject(name: str, size: int, signature: bytes) -> str | None:
    if not name or len(name) > 255 or any(c in "/\\:" or ord(c) < 32 for c in name):
        return "INVALID_FILENAME"
    if size == 0:
        return "EMPTY_FILE"
    if not name.lower().endswith(".xlsx"):
        return "UNSUPPORTED_FILE_TYPE"
    # Only identify the container here. Reading sheets belongs to the isolated importer.
    if signature != _XLSX_SIGNATURE:
        return "INVALID_FILE_SIGNATURE"
    return None


class _Receiver:
    """Callbacks run sequentially on a thread. Keep at most one file handle open."""

    def __init__(self, directory: Path, content_type: str):
        self.directory = directory
        self.parts: list[Part] = []
        self.fields: dict[str, str] = {}
        self.field = ""
        self.filename = ""
        self.file: BinaryIO | None = None
        self.field_data = bytearray()
        self.header = bytearray()
        self.value = bytearray()
        self.disposition: bytes | None = None
        self.complete = False
        _, options = parse_options_header(content_type)
        boundary = options.get(b"boundary")
        if not boundary or len(boundary) > 70 or not boundary.isascii():
            raise ValueError("Invalid boundary")
        self.parser = MultipartParser(
            boundary,
            {
                "on_header_field": self.header_name,
                "on_header_value": self.header_value,
                "on_header_end": self.header_end,
                "on_headers_finished": self.start,
                "on_part_data": self.write,
                "on_part_end": self.finish,
                "on_end": self.end,
            },
        )

    def header_name(self, data: bytes, start: int, end: int) -> None:
        self.header.extend(data[start:end])

    def header_value(self, data: bytes, start: int, end: int) -> None:
        self.value.extend(data[start:end])

    def header_end(self) -> None:
        if self.header.lower() == b"content-disposition":
            if self.disposition is not None:
                raise ValueError("Duplicate disposition")
            self.disposition = bytes(self.value)
        self.header.clear()
        self.value.clear()

    def start(self) -> None:
        kind, opts = parse_options_header(self.disposition)
        self.disposition = None
        self.field = opts.get(b"name", b"").decode()
        if kind != b"form-data":
            raise ValueError("Invalid disposition")
        if self.field == "files" and b"filename" in opts:
            self.filename = opts[b"filename"].decode()
            self.path = self.directory / uuid4().hex
            self.digest = hashlib.sha256()
            # A hard link retains the staging inode's permissions at publication.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = os.open(self.path, flags, 0o600)
            self.file = os.fdopen(fd, "wb")
        elif (
            b"filename" in opts
            or self.field not in UploadMetadata.model_fields
            or self.field in self.fields
        ):
            raise ValueError("Invalid field")

    def write(self, data: bytes, start: int, end: int) -> None:
        chunk = memoryview(data)[start:end]
        if self.file is not None:
            self.file.write(chunk)
            self.digest.update(chunk)
            self.field_data.extend(chunk[: len(_XLSX_SIGNATURE) - len(self.field_data)])
        else:
            # The longest scalar field holds at most 255 Unicode characters.
            if len(self.field_data) + len(chunk) > 1024:
                raise ValueError("Field too long")
            self.field_data.extend(chunk)

    def finish(self) -> None:
        if self.file is not None:
            size = self.file.tell()
            reason = _reject(self.filename, size, bytes(self.field_data))
            if reason is None:
                self.file.flush()
                os.fsync(self.file.fileno())
            self.file.close()
            self.file = None
            self.parts.append(
                Part(
                    self.filename,
                    self.path,
                    self.digest.hexdigest(),
                    size,
                    self.filename.rpartition(".")[2].upper(),
                    reason,
                )
            )
        else:
            self.fields[self.field] = self.field_data.decode()
        self.field_data.clear()

    def end(self) -> None:
        self.complete = True

    def result(self) -> Submission:
        self.parser.finalize()
        if not self.complete or self.file is not None or not self.parts:
            raise ValueError("Incomplete upload")
        return Submission(UploadMetadata.model_validate(self.fields), self.parts)

    def close(self) -> None:
        if self.file is not None:
            self.file.close()


async def _receive(
    receiver: _Receiver, stream: AsyncIterator[bytes], limit: int | None
) -> Submission:
    total = 0
    try:
        async for chunk in stream:
            total += len(chunk)
            if limit is not None and total > limit:
                raise ApplicationError(413, "ODS_UPLOAD_TOO_LARGE", "上传内容超过当前服务限制")
            if chunk:
                await run_in_threadpool(receiver.parser.write, chunk)
        return receiver.result()
    finally:
        await run_in_threadpool(receiver.close)


def ready_for_void(root: Path) -> bool:
    """Check the configured API storage root without creating files or reading originals."""
    try:
        return root.is_absolute() and root.is_dir() and os.access(root, os.R_OK | os.W_OK | os.X_OK)
    except (OSError, ValueError):
        return False


@asynccontextmanager
async def stage(
    root: Path, content_type: str, stream: AsyncIterator[bytes], limit: int | None
) -> AsyncIterator[Submission]:
    if not root.is_absolute():
        raise unavailable()
    try:
        directory = await run_in_threadpool(
            tempfile.TemporaryDirectory, dir=root, prefix=".intake-"
        )
    except OSError:
        raise unavailable() from None
    try:
        try:
            submission = await _receive(
                _Receiver(Path(directory.name), content_type), stream, limit
            )
        except (ValueError, FormParserError):
            raise ApplicationError(
                422, "COMMON_VALIDATION_ERROR", "请检查批次参数和上传内容"
            ) from None
        except OSError:
            raise unavailable() from None
        yield submission
    finally:
        await run_in_threadpool(directory.cleanup)


def verify(root: Path, name: str, size: int, digest: str) -> None:
    path = root / name
    if (
        path.parent != root
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size != size
    ):
        raise unavailable()
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
            raise unavailable()


def publish(root: Path, items: dict[Path, str]) -> None:
    # Exclusive links never overwrite an existing original. Both paths share one filesystem.
    for path, name in items.items():
        os.link(path, root / name)
    if os.name == "posix":
        fd = os.open(root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def rollback(root: Path, items: dict[Path, str]) -> None:
    for path, name in items.items():
        target = root / name
        if target.exists() and not target.is_symlink() and target.samefile(path):
            target.unlink()
