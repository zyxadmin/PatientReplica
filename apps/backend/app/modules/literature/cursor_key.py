"""One local pagination key per installation, under quickstart's existing keys lock."""

import hashlib
import os
import stat
import sys
from pathlib import Path

from cryptography.fernet import Fernet

_VOLUME = Path("/run/literature-key")
_MARKER = "literature.sha256"


def _private(info: os.stat_result) -> None:
    if sys.platform == "win32":
        raise ValueError
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError


def _read(path: Path) -> bytes:
    info = path.lstat()
    _private(info)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 64:
        raise ValueError
    return path.read_bytes()


def _sync(directory: Path) -> None:
    if sys.platform == "win32":
        raise ValueError
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(file: Path, value: bytes) -> None:
    if sys.platform == "win32":
        raise ValueError
    # Keep an interrupted write visible for recovery. Never overwrite a credential.
    pending = file.with_suffix(".pending")
    with pending.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    if _read(pending) != value:
        raise ValueError
    os.link(pending, file)
    pending.unlink()
    _sync(file.parent)


def local_key(keys: Path) -> str | None:
    try:
        for directory in (_VOLUME, keys):
            if directory.is_symlink() or not directory.is_mount():
                return None
            _private(directory.stat())
        key = _VOLUME / "cursor.key"
        marker = keys / _MARKER
        existing = set(_VOLUME.iterdir())
        known = set(keys.iterdir())
        if marker.with_suffix(".pending") in known:
            return None
        if not existing and marker not in known:
            value = Fernet.generate_key()
            _publish(key, value)
            _publish(marker, hashlib.sha256(value).hexdigest().encode("ascii"))
        elif existing != {key} or marker not in known:
            return None
        value = _read(key)
        if hashlib.sha256(value).hexdigest().encode("ascii") != _read(marker):
            return None
        return value.decode("ascii")
    except (OSError, ValueError):
        return None
