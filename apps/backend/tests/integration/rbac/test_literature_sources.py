"""S2 uses real ASGI, SQL, two independent Redis clients and synthetic TCP/TLS."""

import asyncio
import gzip
import json
import logging
import socket
import ssl
import time
from contextlib import asynccontextmanager
from datetime import datetime
from io import StringIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import pytest_asyncio
from httpcore._backends.anyio import AnyIOBackend
from httpcore._backends.mock import AsyncMockStream

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.main import create_app
from tests.integration.captcha.conftest import instance as instance
from tests.integration.captcha.conftest import redis_db as redis_db
from tests.integration.rbac.test_access_http import ORIGIN, PREFIX, body
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_failure_history import consume
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]
ROOT = "/literature-sources"
ONE = ROOT + "/1"
TEST = ONE + "/test"
STATUS = ONE + "/status"
BASE = "https://papers.example.org/private-path"
OFFICIAL = "www.ebi.ac.uk"
ADDRESS = "8.8.8.8"  # Simulated DNS only. No actual connection is allowed.
NEW = {"version": 1, "config": {"api_base_url": BASE, "remark": "private-marker"}}


def response(data=b'{"hitCount":0}', status=200, extra=b""):
    return (
        f"HTTP/1.1 {status} Reply\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\nConnection: close\r\n".encode()
        + extra
        + b"\r\n"
        + data
    )


class Capture(AsyncMockStream):
    def __init__(self, wire, target):
        super().__init__([wire.reply])
        self.wire = wire
        self.data = bytearray()
        self.target = target
        self.tls = None
        self.wait = wire.wait

    async def start_tls(self, ssl_context, server_hostname=None, **kwargs):
        self.tls = (server_hostname, ssl_context.verify_mode, ssl_context.check_hostname)
        return self

    async def write(self, buffer, **kwargs):
        self.data.extend(buffer)

    async def read(self, max_bytes, **kwargs):
        if self.wait:
            self.wire.started.set()
            await self.wait.wait()
        return await super().read(max_bytes, **kwargs)


@asynccontextmanager
async def runtime(api, settings):
    service = create_app(settings)
    async with service.router.lifespan_context(service):
        service.state.auth = api.app.state.auth
        service.state.operation_publisher = api.app.state.operation_publisher
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service), base_url=ORIGIN + PREFIX + "/"
        ) as client:
            yield client


@pytest_asyncio.fixture
async def site(api, instance, redis_db, monkeypatch):
    # Use only the two current isolated endpoints, deny even an accidental real dial.
    sql = api.app.state.settings
    ports = {sql.mysql_port, urlsplit(instance.url).port}
    assert sql.mysql_host == "127.0.0.1" and 3306 not in ports and len(ports) == 2
    wire = SimpleNamespace(
        calls=[],
        resolved=[],
        answers={},
        reply=response(),
        wait=None,
        started=asyncio.Event(),
        forbidden=[],
    )
    original = socket.socket.connect
    original_ex = socket.socket.connect_ex
    loop = asyncio.get_running_loop()
    original_async = loop.sock_connect

    def allowed(address):
        if address[0] != "127.0.0.1" or address[1] not in ports:
            wire.forbidden.append(address)
            raise AssertionError("Unexpected network access")

    async def async_connect(sock, address):
        allowed(address)
        return await original_async(sock, address)

    def connect_ex(sock, address):
        allowed(address)
        return original_ex(sock, address)

    def connect(sock, address):
        allowed(address)

        return original(sock, address)

    def resolve(host, port, *args, **kwargs):
        if isinstance(host, bytes):
            host = host.decode("ascii")
        if host == "127.0.0.1" and port in ports:
            ips = [host]
        else:
            wire.resolved.append(host)
            ips = wire.answers.get(host, [ADDRESS])
        if not ips:
            raise socket.gaierror("synthetic lookup failure")
        return [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (ip, port, 0, 0) if ":" in ip else (ip, port),
            )
            for ip in ips
        ]

    async def dial(self, host, port, *args, **kwargs):
        stream = Capture(wire, (host, port))
        wire.calls.append(stream)
        return stream

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(loop, "sock_connect", async_connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(AnyIOBackend, "connect_tcp", dial)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:9999")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.delenv("PR_BROKER_PASSWORD", raising=False)
    fields = dict(
        redis_url=instance.url,
        captcha_secret="c" * 48,
        rate_limit_secret="r" * 48,
        literature_egress_verified=True,
        literature_protected_networks=("9.9.9.0/24",),
    )
    settings = Settings.model_validate(sql.model_dump() | fields)
    async with runtime(api, settings) as client:
        yield SimpleNamespace(api=api, client=client, cfg=settings, redis=redis_db, wire=wire)
    assert not wire.forbidden


async def snapshot(site):
    [row] = await rows(site.api, "SELECT * FROM literature_source")
    return row


async def source(site, headers=None):
    result = await site.client.get(ROOT, headers=headers or site.api.admin)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    [row] = body(result)["items"]
    assert row["id"] == "1" and row["source_type"] == "europe_pmc"
    return row


async def enable(site, version, expected=200, headers=None):
    r = await site.client.patch(
        STATUS, headers=headers or site.api.admin, json={"version": version, "enabled": True}
    )
    assert r.status_code == expected
    if expected == 409:
        assert r.json()["code"] == "TEST_REQUIRED"
    if expected == 200:
        assert body(r)["enabled"] is True and body(r)["version"] == version + 1


async def probe(site, version=1, headers=None, client=None):
    return await (client or site.client).post(
        TEST, headers=headers or site.api.admin, json={"version": version}
    )


def check_wire(stream, host, path):
    assert stream.target == (ADDRESS, 443)
    assert stream.tls == (host, ssl.CERT_REQUIRED, True)
    request = bytes(stream.data).decode("ascii")
    line, *headers = request.split("\r\n")
    method, url, _ = line.split(" ")
    assert method == "GET" and urlsplit(url).path == path
    assert url.startswith(path + "?") and "#" not in url
    assert parse_qs(urlsplit(url).query, keep_blank_values=True, strict_parsing=True) == {
        "query": ["COPD"],
        "format": ["json"],
        "pageSize": ["1"],
        "resultType": ["idlist"],
    }
    assert request.endswith("\r\n\r\n") and request.count("\r\n\r\n") == 1
    assert "host: " + host in [h.lower() for h in headers]
    for key in ("cookie:", "authorization:", "origin:", "referer:", "csrf", "private-marker"):
        assert key not in request.lower()


async def test_unauthorized_writes_and_conflict(site):
    api, c, w = site.api, site.client, site.wire
    before = await snapshot(site)
    row = await source(site)
    assert row["version"] == 1 and not row["enabled"]
    for verb, path, data in [
        ("PATCH", ONE, NEW),
        ("PATCH", STATUS, {"enabled": True, "version": 1}),
        ("POST", TEST, {"version": 1}),
    ]:
        assert (await c.request(verb, path, json=data, headers=api.user)).status_code == 403
        assert (
            await c.request(verb, path, json=data, headers=api.admin | {"X-CSRF-Token": "bad"})
        ).status_code == 403
        assert (
            await c.request(
                verb, path, json=data, headers=api.admin | {"Origin": "https://other.invalid"}
            )
        ).status_code == 403
    assert not w.calls and not w.resolved and await snapshot(site) == before
    for extra in [
        {"enabled": True},
        {"source_type": "other"},
        {"config": {"token": "not-secret"}},
        {"config": {"requests_per_second": 2}},
        {"config": {"timeout_seconds": 21}},
        {"config": {"timeout_seconds": 2}},
        {"config": {"enabled": True}},
    ]:
        r = await c.patch(ONE, headers=api.admin, json={"version": 1} | extra)
        assert r.status_code == 422 and "not-secret" not in r.text
    r = await c.post(TEST, headers=api.admin, json={"version": 1, "query": "private-marker"})
    assert r.status_code == 422 and "private-marker" not in r.text
    assert await snapshot(site) == before and not w.calls
    assert not any(e.success for e in api.logs)
    replies = await asyncio.gather(
        *[
            c.patch(ONE, headers=api.admin, json={"version": 1, "config": {"name": name}})
            for name in ["Portal A", "Portal B"]
        ]
    )
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = next(body(r) for r in replies if r.status_code == 200)
    saved = await source(site)
    assert saved["version"] == winner["version"] == 2 and saved["updated_by"] == "33"
    assert saved["config"] == row["config"] | {"name": winner["config"]["name"]}
    assert not w.calls


async def test_enable_replace_and_audit(site, caplog, capsys, monkeypatch):
    caplog.set_level("INFO")
    output = StringIO()
    [handler] = [
        item
        for item in logging.getLogger("patient_replica").handlers
        if isinstance(item.formatter, JsonFormatter)
    ]
    assert isinstance(handler, logging.StreamHandler)
    monkeypatch.setattr(handler, "stream", output)
    api, c, w = site.api, site.client, site.wire
    live = await c.get("/health/live")
    assert live.status_code == 200 and live.headers["x-request-id"] in output.getvalue()
    await enable(site, 1, 409)
    assert not w.calls
    first = await probe(site, headers=api.admin)
    ok = body(first)
    assert ok["success"] is True and ok["elapsed_ms"] >= 0 and ok["tested_at"]
    assert len(w.calls) == 1
    check_wire(w.calls[0], OFFICIAL, "/europepmc/webservices/rest/search")
    row = await source(site, api.admin)
    assert not row["enabled"] and row["last_test"]["success"] is True
    issued = datetime.fromisoformat(ok["tested_at"])
    until = datetime.fromisoformat(ok["expires_at"])
    assert issued.utcoffset() is not None and until.utcoffset() is not None
    assert (until - issued).total_seconds() == pytest.approx(900, abs=1)
    assert datetime.fromisoformat(row["last_test"]["expires_at"]) == until
    assert datetime.fromisoformat(row["last_test"]["tested_at"]) == issued
    await enable(site, 1, 200, api.admin)
    changed = body(await c.patch(ONE, headers=api.admin, json=NEW | {"version": 2}))
    assert not changed["enabled"] and changed["version"] == 3
    assert changed["config"] == row["config"] | NEW["config"]
    assert json.loads((await snapshot(site))["config"]) == changed["config"]
    assert (await source(site))["last_test"] is None
    await enable(site, 3, 409)
    assert (await probe(site, version=1)).status_code == 409
    assert len(w.calls) == 1
    await asyncio.sleep(1.05)
    second = await probe(site, 3, api.admin)
    body(second)
    assert len(w.calls) == 2
    check_wire(w.calls[-1], "papers.example.org", "/private-path/search")
    await enable(site, 3, 200, api.admin)
    w.answers["papers.example.org"] = []
    body(await c.patch(STATUS, headers=api.admin, json={"version": 4, "enabled": False}))
    assert not (await source(site))["enabled"] and len(w.calls) == 2
    events = [e for e in api.logs if e.success]
    assert [(e.action, e.operator_id) for e in events] == [
        ("literature_sources." + a, i)
        for a, i in [
            ("test", 33),
            ("enable", 33),
            ("update", 33),
            ("test", 33),
            ("enable", 33),
            ("disable", 33),
        ]
    ]
    change = events[2]
    assert (
        change.details.before_host == OFFICIAL and change.details.after_host == "papers.example.org"
    )
    assert change.details.before_version == 2 and change.details.after_version == 3
    assert change.details.before_enabled and not change.details.after_enabled
    await consume(*[(False, e.model_dump(mode="json")) for e in events])
    [audit] = await rows(
        api, "SELECT id FROM operation_logs WHERE request_id=:rid", rid=change.request_id
    )
    detail = body(await c.get("/operation-logs/" + str(audit["id"]), headers=api.admin))
    assert detail["source"]["after_host"] == "papers.example.org"
    out, err = capsys.readouterr()
    # Application logs bypass the root logger. Require positive capture of both requests.
    emitted = output.getvalue()
    for result in (first, second):
        assert any(
            result.headers["x-request-id"] in line
            and "http_request" in line
            and "test_literature_source" in line
            for line in emitted.splitlines()
        )
    transcript = (
        emitted
        + out
        + err
        + caplog.text
        + json.dumps(detail)
        + "".join(e.model_dump_json() for e in api.logs)
    )
    for forbidden in ("private-marker", "private-path", "COPD", api.admin["X-CSRF-Token"]):
        assert forbidden not in transcript


async def test_destination_and_fail_closed(site):
    api, c, w = site.api, site.client, site.wire
    before = await snapshot(site)
    for url in [
        "http://papers.example.org",
        "https://127.0.0.1",
        "https://[::1]",
        "https://a:b@papers.example.org",
        BASE + "#x",
        BASE + "?q=test",
        BASE + "/%2f",
        BASE + "/../escape",
        "https://papers.example.org:444",
        "https://localhost",
        "https://internal.local",
        "https://metadata",
        "https://papers.example.org\\@other.org/",
    ]:
        for field in ("api_base_url", "website"):
            r = await c.patch(ONE, headers=api.admin, json={"config": {field: url}, "version": 1})
            assert r.status_code == 422 and url not in r.text
    for blocked in (
        "10.0.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "::1",
        "::ffff:127.0.0.1",
        "9.9.9.9",
        "192.0.2.1",
        "fe80::1",
        "fc00::1",
        "224.0.0.1",
    ):
        w.answers["papers.example.org"] = [ADDRESS, blocked]
        r = await c.patch(ONE, headers=api.admin, json=NEW)
        assert r.status_code == 422 and blocked not in r.text
    assert not w.calls and await snapshot(site) == before
    assert "papers.example.org" in w.resolved
    assert not any(e.success for e in api.logs)
    w.answers["papers.example.org"] = [ADDRESS]
    w.answers[OFFICIAL] = []
    body(await c.patch(ONE, headers=api.admin, json=NEW))
    w.answers["papers.example.org"] = ["10.0.0.2"]
    assert (await probe(site, 2)).status_code in {422, 502}
    assert not w.calls
    w.answers["papers.example.org"] = [ADDRESS]
    await asyncio.sleep(1.05)
    locked = site.cfg.model_copy(update={"literature_egress_verified": False})
    async with runtime(api, locked) as other:
        assert (await probe(site, 2, client=other)).status_code == 503
    assert not w.calls


async def test_latest_attempt_and_expiry(site):
    api, w, db = site.api, site.wire, site.redis
    await source(site)
    w.reply = response(extra=b"Set-Cookie: external=upstream-marker; Path=/; Secure\r\n")
    body(await probe(site))
    check_wire(w.calls[0], OFFICIAL, "/europepmc/webservices/rest/search")
    keys = await db.keys("*")
    ttls = {key: await db.pttl(key) for key in keys}
    proof = [key for key, value in ttls.items() if 880000 < value <= 900000]
    assert proof
    for key in proof:
        await db.pexpire(key, 1)
    await asyncio.sleep(1.05)
    await enable(site, 1, 409)
    w.reply = response()
    accepted = body(await probe(site))
    assert accepted["success"] and (await source(site))["last_test"]["success"]
    assert len(w.calls) == 2
    check_wire(w.calls[1], OFFICIAL, "/europepmc/webservices/rest/search")
    assert b"upstream-marker" not in bytes(w.calls[1].data)
    await asyncio.sleep(1.05)
    assert any([await db.pttl(k) > 870000 for k in await db.keys("*")])
    w.wait = asyncio.Event()
    waiting = w.wait
    pending = asyncio.create_task(probe(site))
    try:
        await asyncio.wait_for(w.started.wait(), 4)
        w.wait = None
        await enable(site, 1, 409)
        assert not (await snapshot(site))["enabled"]
        await asyncio.sleep(1.05)
        w.reply = response(b'{"hitCount":false}')
        assert (await probe(site)).status_code == 502
        await enable(site, 1, 409)
        assert not (await snapshot(site))["enabled"]
    finally:
        waiting.set()
        await asyncio.wait_for(pending, 12)
    await enable(site, 1, 409)
    assert not (await snapshot(site))["enabled"]
    assert (await source(site))["last_test"]["success"] is False
    await asyncio.sleep(1.05)
    w.reply = response()
    w.started.clear()
    w.wait = asyncio.Event()
    pending = asyncio.create_task(probe(site))
    try:
        await asyncio.wait_for(w.started.wait(), 4)
        body(await asyncio.wait_for(site.client.patch(ONE, headers=api.admin, json=NEW), 4))
    finally:
        w.wait.set()
        late = await asyncio.wait_for(pending, 12)
    assert late.status_code == 409 and not (await source(site))["enabled"]
    await enable(site, 2, 409)


async def test_independent_clients_and_cooldown(site):
    w = site.wire
    await source(site)
    async with runtime(site.api, site.cfg) as other:
        replies = await asyncio.gather(probe(site), probe(site, client=other))
        assert sorted(r.status_code for r in replies) == [200, 429]
        assert len(w.calls) == 1
        limited = next(r for r in replies if r.status_code == 429)
        assert int(limited.headers["retry-after"]) >= 1
        await asyncio.sleep(1.1)
        w.reply = response(b"private-marker", 429, b"Retry-After: 7\r\n")
        r = await probe(site, client=other)
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 7
        assert "private-marker" not in r.text
        again = await probe(site)
        assert again.status_code == 429 and 5 <= int(again.headers["retry-after"]) <= 7
        assert len(w.calls) == 2
        await enable(site, 1, 409)


async def test_bad_responses_and_deadline(site):
    api, w = site.api, site.wire
    saved = body(
        await site.client.patch(
            ONE, headers=api.admin, json={"version": 1, "config": {"timeout_seconds": 3}}
        )
    )
    assert saved["version"] == 2
    huge = gzip.compress(b'{"hitCount":1,"data":"' + (b"a" * (8 * 1024 * 1024)) + b'"}')
    for idx, reply in enumerate(
        [
            response(b"private-marker", 302, b"Location: https://redirect.example.org/\r\n"),
            response(b"private-marker"),
            response(b"{}"),
            response(b'{"hitCount":"1"}'),
            response(b'{"hitCount":-1}'),
            response(huge, extra=b"Content-Encoding: gzip\r\n"),
        ]
    ):
        w.reply = reply
        r = await probe(site, 2)
        assert r.status_code == 502
        assert "private-marker" not in r.text and "redirect.example.org" not in r.text
        assert len(w.calls) == idx + 1
        await enable(site, 2, 409)
        await asyncio.sleep(1.05)
    w.reply = response()
    w.wait = asyncio.Event()
    start = time.monotonic()
    r = await asyncio.wait_for(probe(site, 2), 5)
    assert r.status_code == 504 and 2.5 <= time.monotonic() - start < 5
    assert len(w.calls) == 7 and not (await source(site))["enabled"]
    assert not any(e.success and e.action == "literature_sources.test" for e in api.logs)


async def test_store_unavailable(site, instance):
    api, w = site.api, site.wire
    await source(site)
    body(await probe(site))
    # A second production runtime with no Redis connection must fail closed.
    offline = site.cfg.model_copy(update={"redis_url": None})
    async with runtime(api, offline) as other:
        assert (await probe(site, client=other)).status_code == 503
        denied = await other.patch(STATUS, headers=api.admin, json={"enabled": True, "version": 1})
        assert denied.status_code in {409, 503} and not (await snapshot(site))["enabled"]
    await asyncio.sleep(1.05)
    body(await probe(site))
    assert (await source(site))["last_test"]["success"] is True
    before = await snapshot(site)
    try:
        await asyncio.to_thread(instance.stop)
        assert (await probe(site)).status_code == 503
        denied = await site.client.patch(
            STATUS, headers=api.admin, json={"enabled": True, "version": 1}
        )
        assert denied.status_code in {409, 503}
        assert len(w.calls) == 2 and await snapshot(site) == before
    finally:
        await asyncio.to_thread(instance.restart)
    body(await probe(site))
    await enable(site, 1)
    try:
        await asyncio.to_thread(instance.stop)
        off = body(
            await site.client.patch(
                STATUS, headers=api.admin, json={"enabled": False, "version": 2}
            )
        )
        assert off["enabled"] is False and off["version"] == 3
        body(await site.client.patch(ONE, headers=api.admin, json=NEW | {"version": 3}))
        saved = await snapshot(site)
        assert not saved["enabled"] and saved["version"] == 4
        assert json.loads(saved["config"])["api_base_url"] == BASE
    finally:
        await asyncio.to_thread(instance.restart)
    assert len(w.calls) == 3 and not (await source(site))["enabled"]
