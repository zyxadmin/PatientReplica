"""Isolated outbound transport. The public hostname never goes through a second DNS lookup."""

import asyncio
import json
import math
import zlib
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Never

import httpx

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.literature import egress_protocol as ipc
from app.modules.literature.destination import Destination, resolve

_LIMIT = ipc.MAX_BODY


def bad_response() -> ApplicationError:
    return ApplicationError(502, "SOURCE_BAD_RESPONSE", "来源返回无效或过大的响应")


def rate_error(seconds: int) -> ApplicationError:
    return ApplicationError(
        429,
        "SOURCE_RATE_LIMITED",
        "来源请求过于频繁，请稍后重试",
        headers={"Retry-After": str(seconds)},
    )


def timed_out() -> ApplicationError:
    return ApplicationError(504, "SOURCE_TIMEOUT", "来源请求超时")


def retry_seconds(value: str | None) -> int:
    if value:
        if value.isascii() and value.isdecimal():
            # Leading zeros do not contribute to the delay. Bound conversion even
            # for an arbitrarily long header and preserve the existing upper limit.
            digits = value.lstrip("0") or "0"
            return max(1, int(digits)) if len(digits) <= 10 else 10**10
        try:
            return max(
                1, math.ceil((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
            )
        except (TypeError, ValueError, OverflowError):
            pass
    return 30


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError("Repeated JSON key")
        result[key] = value
    return result


def _invalid_number(value: str) -> Never:
    raise ValueError("Non-JSON numeric constant")


def _failed(data: dict[str, Any]) -> bool:
    # Some compatible endpoints use an HTTP 200 envelope even for query failures.
    if any(data.get(key) is not True for key in ("success", "ok") if key in data):
        return True
    if any(data.get(key) for key in ("error", "errors", "errorMessage", "errorCode")):
        return True
    for key in ("status", "statusCode", "code"):
        status = str(data.get(key, "")).strip().casefold()
        if status in {"error", "failed", "failure", "invalid", "false"} or (
            len(status) == 3 and status.isascii() and status.isdigit() and int(status) >= 400
        ):
            return True
    return False


async def _read(response: httpx.Response) -> bytes:
    if response.status_code == 429:
        raise rate_error(retry_seconds(response.headers.get("Retry-After")))
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if response.status_code != 200 or media != "application/json":
        raise bad_response()
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"identity", "gzip"}:
        raise bad_response()
    gzip = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    body = bytearray()
    received = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > _LIMIT:
            raise bad_response()
        body.extend(gzip.decompress(chunk, _LIMIT + 1 - len(body)) if gzip else chunk)
        if len(body) > _LIMIT:
            raise bad_response()
    if gzip and (not gzip.eof or gzip.unused_data):
        raise bad_response()
    return bytes(body)


def _decode(body: bytes) -> dict[str, Any]:
    data = json.loads(
        body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number
    )
    if (
        not isinstance(data, dict)
        or type(data.get("hitCount")) is not int
        or data["hitCount"] < 0
        or _failed(data)
    ):
        raise bad_response()
    return data


class LiteratureGateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # No cookie jar, redirects, proxy discovery, ambient credentials or URL access log.
        # Never reuse an IP-keyed TLS connection for a subsequent hostname.
        self.transport = (
            None
            if settings.literature_egress_socket is not None
            else httpx.AsyncHTTPTransport(
                verify=True,
                trust_env=False,
                retries=0,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=0),
            )
        )

    async def close(self) -> None:
        if self.transport is not None:
            await self.transport.aclose()

    async def validate(self, address: Destination, seconds: int) -> None:
        if self.settings.literature_egress_socket is not None:
            await ipc.call(self.settings, "validate", seconds, address)
        else:
            await resolve(address, self.settings)

    async def ready(self) -> None:
        if self.settings.literature_egress_socket is not None:
            # No source is contacted on enable. A stalled local peer is a 503,
            # not the upstream timeout reserved for edits and connection tests.
            try:
                await ipc.call(self.settings, "ready", 3)
            except ApplicationError:
                raise ipc.disabled() from None
        elif not self.settings.literature_egress_verified:
            raise ipc.disabled()

    async def check(self, endpoint: Destination, seconds: int) -> None:
        await self.search(
            endpoint,
            seconds,
            self.target(
                endpoint,
                {"query": "COPD", "format": "json", "resultType": "idlist", "pageSize": "1"},
            ),
        )

    @staticmethod
    def target(endpoint: Destination, params: dict[str, str]) -> httpx.URL:
        # Check the public URL including the encoded cursor before DNS or transport.
        path = endpoint.path + "/search"
        target = httpx.URL(scheme="https", host=endpoint.host, path=path, params=params)
        if len(str(target).encode()) > 6000:
            raise ApplicationError(422, "QUERY_TOO_LONG", "查询过长，请减少检索词或筛选条件")
        return target

    async def search(
        self, endpoint: Destination, seconds: int, target: httpx.URL
    ) -> dict[str, Any]:
        try:
            if self.settings.literature_egress_socket is not None:
                body = await ipc.call(
                    self.settings, "search", seconds, endpoint, dict(target.params)
                )
            else:
                body = await self.fetch(endpoint, seconds, target)
            return _decode(body)
        except (ValueError, RecursionError):
            raise bad_response() from None

    async def fetch(self, endpoint: Destination, seconds: float, target: httpx.URL) -> bytes:
        if self.transport is None:
            raise ipc.disabled()
        try:
            async with asyncio.timeout(seconds):
                ip = await resolve(endpoint, self.settings)
                request = httpx.Request(
                    "GET",
                    target.copy_with(host=ip),
                    headers={
                        "Host": endpoint.host,
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip",
                    },
                    extensions={"sni_hostname": endpoint.host},
                )
                response = await self.transport.handle_async_request(request)
                try:
                    if "cursorMark" in target.params and response.status_code in {400, 410, 422}:
                        raise ApplicationError(
                            409, "CURSOR_INVALID", "分页已失效，请从首页重新查询"
                        )
                    return await _read(response)
                finally:
                    await response.aclose()
        except (TimeoutError, httpx.TimeoutException):
            raise timed_out() from None
        except (httpx.HTTPError, OSError, ValueError, RecursionError, zlib.error):
            raise bad_response() from None
