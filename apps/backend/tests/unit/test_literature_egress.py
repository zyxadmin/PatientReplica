"""Observe the existing gateway and source consumers without any real DNS or HTTP."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.literature import destination
from app.modules.literature import egress_protocol as ipc
from app.modules.literature import source_service as sources
from app.modules.literature.gateway import LiteratureGateway
from app.modules.literature.pagination import Pagination
from app.modules.literature.source_schema import SourceEdit, SourceStatus

SOCKET = "/run/literature/egress.sock"
END = destination.parse("https://api.example.org/base")
PARAMS = {
    "query": "private-search-marker",
    "pageSize": "20",
    "format": "json",
    "resultType": "core",
}


@pytest.fixture
def blocked(monkeypatch):
    events = []

    async def dns(*args, **kwargs):
        events.append("local DNS")
        raise OSError("private-marker")

    async def https(*args, **kwargs):
        events.append("API HTTPS")
        raise OSError("private-marker")

    async def absent(path, *args, **kwargs):
        events.append("socket" if str(path) == SOCKET else "wrong peer")
        raise ConnectionRefusedError("private-marker")

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", dns)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", https)
    monkeypatch.setattr(asyncio, "open_unix_connection", absent, raising=False)
    return events


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("operation", ["check", "count", "list"])
async def test_socket_outage_is_terminal(monkeypatch, blocked, legacy, operation, caplog):
    monkeypatch.setenv("LITERATURE_EGRESS_SOCKET", SOCKET)
    gateway = LiteratureGateway(Settings(literature_egress_verified=legacy))
    try:
        with pytest.raises(ApplicationError) as failure:
            if operation == "check":
                await gateway.check(END, 3)
            else:
                args = PARAMS | (
                    {"cursorMark": "private-cursor"}
                    if operation == "list"
                    else {"pageSize": "1", "resultType": "idlist"}
                )
                await gateway.search(END, 3, gateway.target(END, args))
        assert blocked == ["socket"], "must use only one local socket attempt"
        assert (failure.value.status, failure.value.code) == (503, "SOURCE_EGRESS_DISABLED")
        assert "private-" not in caplog.text + str(failure.value)
    finally:
        await gateway.close()


@pytest.mark.asyncio
async def test_other_deployments_still_require_explicit_verification(blocked):
    gw = LiteratureGateway(Settings())
    try:
        with pytest.raises(ApplicationError) as error:
            await gw.check(END, 3)
        assert error.value.code == "SOURCE_EGRESS_DISABLED" and not blocked
    finally:
        await gw.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answers",
    [
        [],
        ["127.0.0.1"],
        ["169.254.169.254"],
        ["198.18.0.2"],
        ["100.64.0.4"],
        ["192.0.0.1"],
        ["::1"],
        ["::ffff:8.8.8.8"],
        ["2002:0808:0808::1"],
        ["fc00::1"],
        ["fe80::1"],
        ["2001:db8::1"],
        ["8.8.8.8", "10.0.0.1"],
        ["8.8.8.8", "2001:4860:4860::8888"],
        ["9.9.9.9"],
    ],
)
async def test_any_disallowed_answer_denies_whole_target(monkeypatch, answers):
    cfg = Settings(
        literature_egress_verified=True,
        literature_protected_networks=("9.9.9.0/24", "2001:4860::/32"),
    )
    resolver = AsyncMock(return_value=[(0, 0, 0, "", (ip, 443)) for ip in answers])
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolver)
    with pytest.raises(ApplicationError) as error:
        await destination.resolve(END, cfg)
    assert error.value.code == "SOURCE_ADDRESS_INVALID"
    resolver.return_value = [(0, 0, 0, "", ("8.8.8.8", 443))]
    assert await destination.resolve(END, cfg) == "8.8.8.8"


def test_exact_encoded_url_limit():
    n = 6000 - len(str(LiteratureGateway.target(END, PARAMS)).encode())
    args = PARAMS | {"query": PARAMS["query"] + "a" * n}
    assert len(str(LiteratureGateway.target(END, args)).encode()) == 6000
    with pytest.raises(ApplicationError) as error:
        LiteratureGateway.target(END, args | {"query": args["query"] + "a"})
    assert error.value.code == "QUERY_TOO_LONG"


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["edit", "enable", "disable"])
async def test_directory_checks_live_peer_even_with_old_flag(monkeypatch, blocked, action):
    monkeypatch.setenv("LITERATURE_EGRESS_SOCKET", SOCKET)
    gateway = LiteratureGateway(Settings(literature_egress_verified=True))
    config = dict(
        name="Test",
        website="https://www.example.org",
        api_base_url=END.base,
        timeout_seconds=3,
        requests_per_second=1,
        remark="",
    )
    row = SimpleNamespace(
        id=1,
        source_type="europe_pmc",
        enabled=int(action == "disable"),
        version=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=1,
        config=config.copy(),
    )

    @asynccontextmanager
    async def session(*_args, **_kwargs):
        yield object()

    async def annotate(detail):
        detail.test_state = "success"

    save = AsyncMock()
    monkeypatch.setattr(sources.SourceDirectory, "_session", session)
    monkeypatch.setattr(sources.SourceDirectory, "_audit", Mock())
    monkeypatch.setattr(sources.SourceState, "annotate", staticmethod(annotate))
    monkeypatch.setattr(sources.repository, "get", AsyncMock(return_value=row))
    monkeypatch.setattr(sources.repository, "save", save)
    monkeypatch.setattr(sources, "lock_authorized", AsyncMock(return_value=(1, Mock())))
    app = sources.SourceDirectory(None, SimpleNamespace(user_id=1), gateway, None)
    try:
        if action == "disable":
            result = await app.status(1, SourceStatus(version=1, enabled=False), Mock())
            assert not result.enabled and not blocked
            save.assert_awaited_once()
            return
        with pytest.raises(ApplicationError) as error:
            if action == "edit":
                data = SourceEdit(version=1, config={"api_base_url": "https://new.example.org/v2"})
                await app.edit(1, data, Mock(), Mock())
            else:
                await app.status(1, SourceStatus(version=1, enabled=True), Mock())
        assert error.value.code == "SOURCE_EGRESS_DISABLED"
        assert blocked == ["socket"]
        save.assert_not_awaited()
        assert row.enabled == 0 and row.config == config
    finally:
        await gateway.close()


@pytest.mark.parametrize("values", [[], ["9.9.9.0/24", "2001:db8::/32"]])
def test_valid_networks_reach_both_processes(monkeypatch, values):
    monkeypatch.setenv("LITERATURE_PROTECTED_NETWORKS", json.dumps(values))
    api = Settings(literature_egress_socket=SOCKET)
    server = Settings()
    assert list(map(str, server.literature_protected_networks)) == values
    assert ipc.policy_id(server) == ipc.policy_id(api)
    if values:
        assert ipc.policy_id(server) != ipc.policy_id(Settings(literature_protected_networks=()))


@pytest.mark.parametrize(
    "values",
    [
        [True],
        [12],
        ["9.9.9.0/24", False],
        ["192.168.1.5/24"],
        ["2001:db8::/129"],
        ["garbage"],
        [None],
    ],
)
def test_unusable_networks_do_not_start_sender(monkeypatch, values):
    monkeypatch.setenv("LITERATURE_PROTECTED_NETWORKS", json.dumps(values))
    with pytest.raises(ValidationError):
        Settings()


def cursor_frame(mark):
    cfg = Settings()
    params = PARAMS | {
        "query": '((TITLE_ABS:"COPD")) NOT PUB_TYPE:"Retracted Publication"',
        "cursorMark": mark,
    }
    frame = ipc.Command(
        version=1,
        policy=ipc.policy_id(cfg),
        deadline=time.monotonic() + 3,
        operation="search",
        host=END.host,
        path=END.path,
        params=params,
    )
    return ipc.decode_command(frame.model_dump_json().encode(), cfg)


@pytest.mark.parametrize("mark", ["a\u00a0b", "a\u3000b", "x\u2028y", "+" * 1024, "字" * 341 + "a"])
def test_valid_cursor_round_trip_through_local_channel(mark):
    pages = Pagination.configured(Settings(literature_cursor_key=Fernet.generate_key().decode()))
    token, _, _ = pages.issue(mark, b"session", None)
    raw = pages.open(token, b"session")
    cmd = cursor_frame(raw)
    target = LiteratureGateway.target(cmd.endpoint(), cmd.params)
    assert target.params["cursorMark"] == mark


@pytest.mark.parametrize("mark", ["", "a\tb", "a\u200bb", "x" * 1025, "字" * 342])
def test_unusable_cursor_never_leaves_sender(mark):
    with pytest.raises(ApplicationError):
        cursor_frame(mark).endpoint()
