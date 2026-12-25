"""Use one canonical endpoint for validation, display, and the actual TLS request."""

import asyncio
import re
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network

from app.core.config import Settings
from app.core.exceptions import ApplicationError

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_ADDRESS = re.compile(
    rf"https://(?P<host>(?:{_LABEL}\.)+[A-Za-z]{{2,63}})(?::443)?"
    r"(?P<path>(?:/[A-Za-z0-9._~-]+)*)/?",
    re.ASCII | re.I,
)
_LOCAL = (
    "localhost",
    "local",
    "internal",
    "invalid",
    "test",
    "example",
    "onion",
    "home.arpa",
    "lan",
    "localdomain",
)
# Do not allow transition mechanisms to embed a second, unverified destination.
_SPECIAL = tuple(
    ip_network(value)
    for value in (
        "192.0.0.0/24",
        "192.88.99.0/24",
        "2001::/23",
        "2002::/16",
        "3fff::/20",
    )
)
_V6_GLOBAL = ip_network("2000::/3")


def bad_endpoint() -> ApplicationError:
    return ApplicationError(
        422, "SOURCE_ADDRESS_INVALID", "请使用可访问的公网 HTTPS 域名和规范路径"
    )


@dataclass(frozen=True)
class Destination:
    host: str
    path: str

    @property
    def base(self) -> str:
        return "https://" + self.host + self.path


def parse(value: str) -> Destination:
    match = _ADDRESS.fullmatch(value)
    if not match:
        raise bad_endpoint()
    host = match["host"].lower()
    path = match["path"]
    if len(host) > 253 or host.endswith(tuple("." + t for t in _LOCAL)) or host in _LOCAL:
        raise bad_endpoint()
    if any(part in {".", ".."} for part in path.split("/")):
        raise bad_endpoint()
    return Destination(host, path)


def safe_host(value: str) -> str | None:
    try:
        return parse(value).host
    except ApplicationError:
        return None


def permitted(ip: IPv4Address | IPv6Address, settings: Settings) -> bool:
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
        return False
    if isinstance(ip, IPv6Address) and (ip.scope_id or ip.ipv4_mapped or ip not in _V6_GLOBAL):
        return False
    return not any(ip in net for net in (*_SPECIAL, *settings.literature_protected_networks))


async def resolve(address: Destination, settings: Settings) -> str:
    if not settings.literature_egress_verified:
        raise ApplicationError(503, "SOURCE_EGRESS_DISABLED", "服务端尚未确认出口隔离")
    try:
        answers = await asyncio.get_running_loop().getaddrinfo(
            address.host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
        ips = [ip_address(str(result[4][0])) for result in answers]
    except (OSError, ValueError):
        raise bad_endpoint() from None
    if not ips or not all(permitted(ip, settings) for ip in ips):
        raise bad_endpoint()
    return str(ips[0])
