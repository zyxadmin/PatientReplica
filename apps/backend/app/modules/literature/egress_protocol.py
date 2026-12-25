"""Versioned, one-shot local transport. Only public search inputs cross this boundary."""

import asyncio
import hashlib
import json
import socket
import struct
import time
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.literature.destination import Destination, parse

SOCKET = "/run/literature/egress.sock"
UID = 10001
MAX_COMMAND = 32768
MAX_BODY = 8 * 1024 * 1024
Operation = Literal["ready", "validate", "search"]
_ERRORS = {
    "SOURCE_ADDRESS_INVALID": (422, "请使用可访问的公网 HTTPS 域名和规范路径"),
    "SOURCE_BAD_RESPONSE": (502, "来源返回无效或过大的响应"),
    "SOURCE_TIMEOUT": (504, "来源请求超时"),
    "CURSOR_INVALID": (409, "分页已失效，请从首页重新查询"),
    "QUERY_TOO_LONG": (422, "查询过长，请减少检索词或筛选条件"),
    "SOURCE_RATE_LIMITED": (429, "来源请求过于频繁，请稍后重试"),
}


def valid_cursor_mark(mark: str) -> bool:
    return not any(unicodedata.category(c).startswith("C") for c in mark) and (
        0 < len(mark.encode()) <= 1024
    )


def disabled() -> ApplicationError:
    return ApplicationError(503, "SOURCE_EGRESS_DISABLED", "服务端尚未确认出口隔离")


def policy_id(config: Settings) -> str:
    protected = sorted(map(str, config.literature_protected_networks))
    return hashlib.sha256(json.dumps(protected).encode()).hexdigest()


def check_peer(writer: asyncio.StreamWriter) -> None:
    sock = writer.get_extra_info("socket")
    creds = sock.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED", 17), 12)
    if struct.unpack("3i", creds)[1] != UID:
        raise disabled()


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    version: int = Field(ge=1, le=1)
    policy: str
    deadline: float = Field(allow_inf_nan=False)
    operation: Operation
    host: str = Field(max_length=253)
    path: str = Field(max_length=1024)
    params: dict[str, str]

    def endpoint(self) -> Destination:
        address = Destination(self.host, self.path)
        if len(address.base) > 1024 or parse(address.base) != address:
            raise disabled()
        if self.operation == "validate":
            if self.params:
                raise disabled()
            return address
        args = self.params
        keys = {"format", "query", "pageSize", "resultType"}
        if args.get("format") != "json" or set(args) not in (keys, keys | {"cursorMark"}):
            raise disabled()
        query = args["query"]
        if query != "COPD" and not (
            query.startswith('((TITLE_ABS:"')
            and query.endswith(') NOT PUB_TYPE:"Retracted Publication"')
        ):
            raise disabled()
        if args["resultType"] == "core":
            if args["pageSize"] not in ("20", "50", "100") or query == "COPD":
                raise disabled()
            cursor = args.get("cursorMark", "*")
            if not valid_cursor_mark(cursor):
                raise disabled()
        elif args["resultType"] != "idlist" or args["pageSize"] != "1" or "cursorMark" in args:
            raise disabled()
        return address


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise disabled()
    return values


async def receive(reader: asyncio.StreamReader, limit: int) -> bytes:
    length = int.from_bytes(await reader.readexactly(4), "big")
    if not 0 < length <= limit:
        raise disabled()
    return await reader.readexactly(length)


async def send(writer: asyncio.StreamWriter, body: bytes) -> None:
    writer.write(len(body).to_bytes(4, "big") + body)
    await writer.drain()


def decode_command(body: bytes, settings: Settings) -> Command:
    cmd = Command.model_validate(json.loads(body.decode(), object_pairs_hook=_unique))
    if cmd.policy != policy_id(settings) or cmd.deadline > time.monotonic() + 20:
        raise disabled()
    if cmd.operation == "ready" and (cmd.host or cmd.path or cmd.params):
        raise disabled()
    return cmd


def error_body(exc: ApplicationError) -> bytes:
    if exc.code not in _ERRORS:
        return b"E"
    seconds = (exc.headers or {}).get("Retry-After", "0")
    return f"E{exc.code}:{seconds}".encode()


def _response(data: bytes, operation: Operation) -> bytes:
    if data == b"O" and operation != "search":
        return b""
    if operation == "search" and data.startswith(b"J"):
        return data[1:]
    if data.startswith(b"E") and len(data) <= 96:
        code, _, delay = data[1:].decode("ascii").partition(":")
        if code in _ERRORS and delay.isdecimal():
            status, message = _ERRORS[code]
            headers = None
            if code == "SOURCE_RATE_LIMITED":
                headers = {"Retry-After": str(max(1, min(int(delay), 10**10)))}
            raise ApplicationError(status, code, message, headers=headers)
    raise disabled()


async def call(
    settings: Settings,
    operation: Operation,
    seconds: int,
    address: Destination | None = None,
    params: dict[str, str] | None = None,
) -> bytes:
    if settings.literature_egress_socket != SOCKET or not 3 <= seconds <= 20:
        raise disabled()
    try:
        async with asyncio.timeout(seconds):
            cmd = Command(
                version=1,
                policy=policy_id(settings),
                deadline=time.monotonic() + seconds,
                operation=operation,
                host=address.host if address else "",
                path=address.path if address else "",
                params=params or {},
            )
            body = cmd.model_dump_json().encode()
            if len(body) > MAX_COMMAND:
                raise disabled()
            connect = getattr(asyncio, "open_unix_connection", None)
            if connect is None:
                raise disabled()
            reader, writer = await connect(SOCKET)
            try:
                check_peer(writer)
                await send(writer, body)
                return _response(await receive(reader, MAX_BODY + 1), operation)
            finally:
                writer.close()
    except TimeoutError:
        raise ApplicationError(504, "SOURCE_TIMEOUT", "来源请求超时") from None
    except (OSError, ValueError, asyncio.IncompleteReadError):
        raise disabled() from None
