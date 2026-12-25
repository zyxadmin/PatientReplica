"""S3 observes real ASGI requests, two isolated stores and the S2 synthetic TLS wire."""

import asyncio
import base64
import json
import logging
import ssl
import time
from contextlib import asynccontextmanager
from datetime import datetime
from io import StringIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from app.core.config import Settings
from app.core.logging import JsonFormatter
from tests.integration.rbac.test_access_http import body, grant
from tests.integration.rbac.test_literature_sources import (
    ADDRESS,
    NEW,
    OFFICIAL,
    ONE,
    STATUS,
    enable,
    probe,
    response,
    runtime,
    source,
)
from tests.integration.rbac.test_literature_sources import api as api
from tests.integration.rbac.test_literature_sources import instance as instance
from tests.integration.rbac.test_literature_sources import isolated as isolated
from tests.integration.rbac.test_literature_sources import pytestmark as pytestmark
from tests.integration.rbac.test_literature_sources import redis_db as redis_db
from tests.integration.rbac.test_literature_sources import seeded as seeded
from tests.integration.rbac.test_literature_sources import site as site

OPTIONS = "/literature-options"
COUNT = "/literature-counts"
LIST = "/literature-results"
SOURCE = {"source_id": "1", "source_version": 2}
COPD = {**SOURCE, "disease_id": "1", "disease_version": 1}
TERMS = "X-Literature-Terms"
CURSOR = "X-Literature-Cursor"
GROUP = '(TITLE_ABS:"chronic obstructive pulmonary disease" OR TITLE_ABS:"COPD")'
DEFAULT = " AND OPEN_ACCESS:Y AND IN_EPMC:Y"
EXCLUDE = ' NOT PUB_TYPE:"Retracted Publication"'
PUBLIC = "airway specimen"
RAW = "opaque+" + PUBLIC + "/=="
PAPER = {
    "source": "MED",
    "id": "12345",
    "pmid": "12345",
    "pmcid": "PMC345",
    "title": "Sample title",
    "authorString": "Test A",
    "journalTitle": "Sample Journal",
    "journalInfo": {"journal": {"title": "Sample Journal"}},
    "firstPublicationDate": "2022-05-18",
    "pubYear": "2022",
    "language": "eng",
    "abstractText": "Plain <b>text</b>",
    "isOpenAccess": "Y",
    "inEPMC": "Y",
    "license": "cc by-nc",
    "pubTypeList": {"pubType": ["Review"]},
    "fullTextUrlList": {"fullTextUrl": [{"url": "https://external.invalid/skip"}]},
}


def encoded(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def terms(**values):
    return encoded(json.dumps(values, ensure_ascii=False).encode())


def page(*items, cursor=None, total=41):
    data = {"resultList": {"result": list(items)}, "hitCount": total}
    if cursor is not None:
        data["nextCursorMark"] = cursor
    return response(json.dumps(data).encode())


def configured(site, key):
    return Settings.model_validate(site.cfg.model_dump() | {"literature_cursor_key": key})


@asynccontextmanager
async def ready(site):
    key = Fernet.generate_key().decode()
    async with runtime(site.api, configured(site, key)) as c:
        # The options operation must exist before relying on a new key or schema.
        info = success(await c.get(OPTIONS, headers=site.api.admin))
        assert info["sources"] == [] and not site.wire.calls
        body(await probe(site))
        await enable(site, 1)
        assert len(site.wire.calls) == 1
        await asyncio.sleep(1.08)
        yield SimpleNamespace(client=c, site=site, key=key, wire=site.wire)


async def get(
    ctx, path=COUNT, params=COPD, *, token=None, words=None, extra=(), auth=None, client=None
):
    headers = list((auth or ctx.site.api.admin).items())
    if token is not None:
        headers.append((CURSOR, token))
    if words is not None:
        headers.append((TERMS, words))
    return await (client or ctx.client).get(path, params=params, headers=headers + list(extra))


def success(reply):
    data = body(reply)
    assert "no-store" in reply.headers["cache-control"]
    return data


def wire(ctx, index, query, *, size=None, cursor=None, host=OFFICIAL):
    assert len(ctx.wire.calls) == index + 1
    stream = ctx.wire.calls[index]
    assert stream.target == (ADDRESS, 443)
    assert stream.tls == (host, ssl.CERT_REQUIRED, True)
    raw = bytes(stream.data).decode("ascii")
    line, *headers = raw.split("\r\n")
    method, url, _ = line.split(" ")
    path = "/europepmc/webservices/rest/search" if host == OFFICIAL else "/private-path/search"
    assert method == "GET" and url.startswith(path + "?") and "#" not in url
    assert len("https://" + host + url) <= 6000
    expect = {
        "format": ["json"],
        "query": [query],
        "resultType": ["core" if size else "idlist"],
        "pageSize": [str(size or 1)],
    }
    if cursor is not None:
        expect["cursorMark"] = [cursor]
    assert parse_qs(urlsplit(url).query, keep_blank_values=True, strict_parsing=True) == expect
    assert "host: " + host in [h.lower() for h in headers]
    assert raw.endswith("\r\n\r\n") and raw.count("\r\n\r\n") == 1
    assert not any(
        k in raw.lower()
        for k in (
            "x-literature-",
            "cookie:",
            "authorization:",
            "csrf",
            "origin:",
            "referer:",
            "x-ods-",
        )
    )


async def rejected(ctx, status, *, code=None, **kwargs):
    calls = len(ctx.wire.calls)
    resolved = list(ctx.wire.resolved)
    reply = await get(ctx, **kwargs)
    assert reply.status_code == status, (reply.request.url.path, reply.status_code)
    assert len(ctx.wire.calls) == calls and ctx.wire.resolved == resolved
    assert reply.json()["data"] is None
    if code:
        assert reply.json()["code"] == code
    return reply


async def test_options_defaults_count_then_list(site):
    async with ready(site) as ctx:
        result = success(await ctx.client.get(OPTIONS, headers=site.api.admin))
        [item] = result["sources"]
        assert set(item) == {"id", "version", "name", "host", "is_default", "capabilities"}
        assert (item["id"], item["version"], item["host"], item["is_default"]) == (
            "1",
            2,
            OFFICIAL,
            True,
        )
        assert item["capabilities"] and len(result["diseases"]) == 3
        disease = next(d for d in result["diseases"] if d["id"] == "1")
        assert disease["version"] == 1 and disease["keywords"] == [
            "chronic obstructive pulmonary disease",
            "COPD",
        ]
        assert not {"config", "updated_by", "remark", "website", "api_base_url"} & disease.keys()
        assert "api_base_url" not in json.dumps(result)
        assert len(ctx.wire.calls) == 1
        ctx.wire.reply = response(b'{"hitCount":47,"nextCursorMark":"count-only"}')
        count = success(await get(ctx))
        query = "(" + GROUP + DEFAULT + ")" + EXCLUDE
        wire(ctx, 1, query)
        assert count["hit_count"] == 47 and count["effective_query"] == query
        assert all(count[k] == v for k, v in COPD.items())
        assert datetime.fromisoformat(count["queried_at"]).tzinfo
        assert "count-only" not in json.dumps(count) and "items" not in count
        await asyncio.sleep(1.08)
        ctx.wire.reply = page(PAPER, {"source": "PPR", "id": "PPR333", "title": "Other"}, total=2)
        data = success(await get(ctx, LIST))
        wire(ctx, 2, query, size=20)
        assert (
            data["hit_count"] == 2 and data["effective_query"] == query and not data["next_cursor"]
        )
        assert all(data[k] == v for k, v in COPD.items())
        assert datetime.fromisoformat(data["queried_at"]).tzinfo
        med, other = data["items"]
        assert (med["pmid"], med["pmcid"], med["doi"]) == ("12345", "PMC345", None)
        assert med["title"] == PAPER["title"] and med["abstract"] == PAPER["abstractText"]
        assert med["authors"] == "Test A" and med["journal"] == "Sample Journal"
        assert med["publication_date"] == "2022-05-18" and med["date_precision"] == "day"
        assert med["language"] == "eng" and med["publication_types"] == ["Review"]
        assert med["open_access"] and med["in_epmc"]
        assert med["license"] == "cc by-nc" and med["license_verified"] is False
        assert med["retraction_status"] == "not_marked"
        assert med["landing_url"] == "https://europepmc.org/article/MED/12345"
        assert other["id"] == "PPR333" and other["source"] == "PPR" and other["pmid"] is None
        assert other["retraction_status"] == "unknown"
        assert other["landing_url"] in (None, "https://europepmc.org/article/PPR/PPR333")
        assert "external.invalid" not in json.dumps(data)
        for article in (med, other):
            assert (article["source_id"], article["source_version"], article["host"]) == (
                "1",
                2,
                OFFICIAL,
            )


async def test_unlisted_terms_filters_and_same_query(site):
    async with ready(site) as ctx:
        words = terms(
            temporary_terms=["bronchiectasis", "气道炎症"], extra_terms=["airflow", "wheeze"]
        )
        params = SOURCE | {
            "year_from": 2021,
            "year_to": 2025,
            "open_access": "false",
            "in_epmc": "false",
            "languages": "eng",
            "sources": "MED",
            "publication_types": ["Systematic Review", "Meta-Analysis"],
        }
        query = (
            '((TITLE_ABS:"bronchiectasis" OR TITLE_ABS:"气道炎症") AND '
            '(TITLE_ABS:"airflow" OR TITLE_ABS:"wheeze") AND PUB_YEAR:[2021 TO 2025] '
            'AND LANG:eng AND (PUB_TYPE:"Systematic Review" OR PUB_TYPE:"Meta-Analysis") '
            "AND SRC:MED)" + EXCLUDE
        )
        ctx.wire.reply = response(b'{"hitCount":0}')
        result = success(await get(ctx, params=params, words=words))
        assert result["hit_count"] == 0 and result["effective_query"] == query
        wire(ctx, 1, query)
        await asyncio.sleep(1.08)
        ctx.wire.reply = page(total=0)
        data = success(await get(ctx, LIST, params | {"page_size": 100}, words=words))
        wire(ctx, 2, query, size=100)
        assert data["items"] == [] and data["hit_count"] == 0 and data["next_cursor"] is None
        for index, (flag, remaining) in enumerate(
            [("open_access", "IN_EPMC:Y"), ("in_epmc", "OPEN_ACCESS:Y")], 3
        ):
            await asyncio.sleep(1.08)
            success(await get(ctx, params=COPD | {flag: "false"}))
            wire(ctx, index, "(" + GROUP + " AND " + remaining + ")" + EXCLUDE)


async def test_input_and_authority_fail_before_dns(site):
    async with ready(site) as ctx:
        good = terms(temporary_terms=[PUBLIC])
        for path in (COUNT, LIST):
            await rejected(ctx, 403, path=path, auth=site.api.user)
            await rejected(ctx, 401, path=path, auth={"Accept": "application/json"})
            for bad in [
                {"query": PUBLIC},
                {"temporary_terms": PUBLIC},
                {"cursor": RAW},
                {"source_version": 0},
                {"year_from": "2021 OR 1"},
                {"year_from": 2024, "year_to": 2021},
                {"languages": "*"},
                {"publication_types": "anything"},
                {"licenses": "unverified"},
                {"sources": "BAD"},
                {"open_access": "sometimes"},
                {"exclude_retracted": "false"},
            ]:
                reply = await rejected(ctx, 422, path=path, params=COPD | bad)
                assert PUBLIC not in reply.text
            await rejected(ctx, 422, path=path, params={**COPD, "source_id": ["1", "2"]})
            await rejected(ctx, 422, path=path, params=SOURCE)
            await rejected(ctx, 422, path=path, params=SOURCE | {"disease_id": "1"})
            await rejected(ctx, 422, path=path, params=SOURCE | {"disease_version": 1}, words=good)
            await rejected(ctx, 422, path=path, words=good)
            await rejected(
                ctx, 422, path=path, params=SOURCE, words=good, extra=[(TERMS.lower(), good)]
            )
            for bad in [
                "",
                good + "=",
                "++//",
                "A" * 3073,
                encoded(b"\xff"),
                encoded(b"[]"),
                encoded(b'{"temporary_terms":["a"],"temporary_terms":["b"]}'),
                terms(unknown=[PUBLIC]),
                terms(temporary_terms=[]),
                terms(temporary_terms=[PUBLIC], extra_terms=["x"] * 6),
                terms(temporary_terms=["a", "b", "c", "d", "e", "f"]),
                terms(temporary_terms=["a" * 81]),
                terms(temporary_terms=[42]),
                terms(temporary_terms=[PUBLIC], extra_terms=["病历号 ABC123"]),
                terms(temporary_terms=["MRN X123"]),
                terms(temporary_terms=["患者编号 ABC123"]),
                terms(temporary_terms=["test OR private"]),
                terms(temporary_terms=['x" OR "*"']),
                terms(temporary_terms=["Test 12345678901"]),
            ]:
                reply = await rejected(ctx, 422, path=path, params=SOURCE, words=bad)
                assert PUBLIC not in reply.text and "ABC123" not in reply.text
                if len(bad) > 6:
                    assert bad not in reply.text
        await rejected(ctx, 422, token="not-for-count")
        await rejected(ctx, 422, params=COPD | {"page_size": 20})
        await rejected(ctx, 422, path=LIST, params=COPD | {"page_size": 25})
        await rejected(ctx, 422, path=LIST, token="a", extra=[(CURSOR.lower(), "b")])
        await rejected(ctx, 422, path=LIST, token="b" * 4097)
        long = terms(
            temporary_terms=[c * 80 for c in "甲乙丙丁戊"], extra_terms=[c * 80 for c in "己庚辛壬"]
        )
        assert len(long) < 3072
        await rejected(ctx, 422, params=SOURCE, words=long)
        assert len(ctx.wire.calls) == 1
        success(await get(ctx))


async def test_shared_limit_disabled_source_and_missing_dependencies(site):
    async with ready(site) as ctx:
        await rejected(ctx, 503, client=site.client)
        async with runtime(
            site.api, configured(site, ctx.key).model_copy(update={"redis_url": None})
        ) as off:
            await rejected(ctx, 503, client=off)
        async with runtime(site.api, configured(site, ctx.key)) as other:
            body(await probe(site, version=2))
            limited = await rejected(ctx, 429, client=other)
            assert int(limited.headers["Retry-After"]) >= 1
            await asyncio.sleep(1.1)
            ctx.wire.reply = response(b"private", 429, b"Retry-After: 00000000007\r\n")
            reply = await get(ctx)
            assert reply.status_code == 429 and reply.headers["Retry-After"] == "7"
            assert "private" not in reply.text
            again = await rejected(ctx, 429, path=LIST, client=other)
            assert 4 <= int(again.headers["Retry-After"]) <= 7
            assert (await probe(site, version=2)).status_code == 429 and len(ctx.wire.calls) == 3
        body(
            await ctx.client.patch(
                STATUS, headers=site.api.admin, json={"version": 2, "enabled": False}
            )
        )
        await rejected(ctx, 409, params=COPD | {"source_version": 3}, code="SOURCE_DISABLED")
        assert success(await ctx.client.get(OPTIONS, headers=site.api.admin))["sources"] == []


async def test_source_errors_and_retraction_are_not_empty(site):
    async with ready(site) as ctx:
        other = PAPER | {
            "id": "6789",
            "pmid": "6789",
            "pmcid": "PMC6789",
            "title": "Second article",
        }
        retracted = other | {"pubTypeList": {"pubType": ["Review", "Retracted Publication"]}}
        cases = [
            (COUNT, response(b"{}")),
            (COUNT, response(b'{"hitCount":true}')),
            (COUNT, response(b"private-upstream")),
            (LIST, response(b'{"hitCount":1}')),
            (LIST, page(PAPER, cursor="x" * 1025)),
            (LIST, page(PAPER, cursor="raw\nsecret")),
        ]
        for index, (path, raw) in enumerate(cases, 2):
            ctx.wire.reply = raw
            reply = await get(ctx, path)
            assert reply.status_code == 502 and reply.json()["data"] is None
            assert "private-upstream" not in reply.text and PAPER["title"] not in reply.text
            assert len(ctx.wire.calls) == index
            await asyncio.sleep(1.07)
        ctx.wire.reply = page(PAPER, retracted, total=2)
        conflict = await get(ctx, LIST)
        body(conflict, 502, "RETRACTION_CONFLICT")
        assert PAPER["title"] not in conflict.text and other["title"] not in conflict.text
        await asyncio.sleep(1.08)
        ctx.wire.reply = page(PAPER, other, total=2)
        data = success(await get(ctx, LIST))
        assert data["hit_count"] == 2
        assert [(r["source"], r["id"]) for r in data["items"]] == [
            ("MED", "12345"),
            ("MED", "6789"),
        ]
        await asyncio.sleep(1.08)
        # A title alone is not a retraction marker.
        title = "Retracted Publication policy review"
        ctx.wire.reply = page(PAPER | {"title": title}, total=1)
        assert success(await get(ctx, LIST))["items"][0]["title"] == title


async def test_cursor_disease_version_and_normal_next_page(site):
    async with ready(site) as ctx:
        ctx.wire.reply = page(PAPER, cursor="next+med/ABC=")
        first = success(await get(ctx, LIST))
        token = first["next_cursor"]
        query = "(" + GROUP + DEFAULT + ")" + EXCLUDE
        wire(ctx, 1, query, size=20)
        for change in [{"disease_id": "2"}, {"disease_version": 2}, {"in_epmc": "false"}]:
            await rejected(
                ctx, 409, code="CURSOR_INVALID", path=LIST, params=COPD | change, token=token
            )
        await asyncio.sleep(1.08)
        ctx.wire.reply = page(PAPER | {"id": "6789", "pmid": "6789"}, cursor="last")
        second = success(await get(ctx, LIST, token=token))
        wire(ctx, 2, query, size=20, cursor="next+med/ABC=")
        assert second["items"][0]["id"] == "6789"
        assert second["cursor_fingerprint"] != first["cursor_fingerprint"]
        assert second["next_cursor"] and second["next_cursor"] != token
        body(
            await ctx.client.patch(
                "/literature-diseases/1",
                headers=site.api.admin,
                json={"enabled": False, "version": 1},
            )
        )
        await rejected(ctx, 409, path=LIST, token=second["next_cursor"])
        await rejected(ctx, 409, params=COPD | {"disease_version": 2})
        info = success(await ctx.client.get(OPTIONS, headers=site.api.admin))
        assert {d["id"] for d in info["diseases"]} == {"2", "3"}


async def test_disease_with_extra_terms(site):
    async with ready(site) as ctx:
        words = terms(extra_terms=["smoking"])
        query = "(" + GROUP + ' AND (TITLE_ABS:"smoking")' + DEFAULT + ")" + EXCLUDE
        ctx.wire.reply = response(b'{"hitCount":41}')
        count = success(await get(ctx, words=words))
        wire(ctx, 1, query)
        assert count["effective_query"] == query and count["hit_count"] == 41
        await asyncio.sleep(1.08)
        ctx.wire.reply = page(PAPER, cursor="next")
        data = success(await get(ctx, LIST, words=words))
        assert data["effective_query"] == query and data["next_cursor"]
        wire(ctx, 2, query, size=20)
        await rejected(
            ctx,
            409,
            code="CURSOR_INVALID",
            path=LIST,
            token=data["next_cursor"],
            words=terms(extra_terms=["exercise"]),
        )


@pytest.fixture
def observed_sql():
    calls = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        calls.append((id(conn.engine), statement, parameters))

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        yield calls
    finally:
        event.remove(Engine, "before_cursor_execute", capture)


async def observe_instance(client, calls, output, monkeypatch):
    # Each startup replaces the application logger's handler.
    [handler] = [
        h
        for h in logging.getLogger("patient_replica").handlers
        if isinstance(h.formatter, JsonFormatter)
    ]
    monkeypatch.setattr(handler, "stream", output)
    check = await client.get("/health/live")
    assert check.status_code == 200 and check.headers["x-request-id"] in output.getvalue()
    state = client._transport.app.state
    for factory in (state.sessions, state.auth.sessions):
        async with factory() as session:
            engine = id(session.bind.sync_engine)
            start = len(calls)
            value = "sql-observer-" + str(start)
            assert await session.scalar(text("SELECT :marker"), {"marker": value}) == value
            assert any(
                e == engine and "SELECT" in sql and value in repr(params)
                for e, sql, params in calls[start:]
            )


async def test_cursor_round_trip_binding_and_privacy(
    site, monkeypatch, caplog, capsys, observed_sql
):
    output = StringIO()
    await observe_instance(site.client, observed_sql, output, monkeypatch)
    async with ready(site) as ctx:
        await observe_instance(ctx.client, observed_sql, output, monkeypatch)
        caplog.set_level("INFO")
        await grant(site.api, 10, "literature.search")
        words = terms(temporary_terms=[PUBLIC])
        params = SOURCE | {"page_size": 50}
        query = '((TITLE_ABS:"' + PUBLIC + '")' + DEFAULT + ")" + EXCLUDE
        ctx.wire.reply = page(PAPER, cursor=RAW, total=140)
        # Nothing beyond the source test record and global request gate may be stored.
        initial = {key: await site.redis.get(key) async for key in site.redis.scan_iter()}
        assert initial and all(key.startswith(b"literature:{1}:test:") for key in initial)
        first = await get(ctx, LIST, params, words=words)
        data = success(first)
        wire(ctx, 1, query, size=50)
        token = data["next_cursor"]
        fp = data["cursor_fingerprint"]
        assert token.isascii() and 1 <= len(token) <= 4096 and fp and token != fp
        assert RAW not in first.text and "opaque+" not in first.text
        f = Fernet(ctx.key.encode())
        issued = f.extract_timestamp(token.encode())
        assert abs(issued - time.time()) < 10
        expired = f.encrypt_at_time(f.decrypt(token.encode()), int(time.time()) - 903).decode()
        async with runtime(site.api, configured(site, Fernet.generate_key().decode())) as rotated:
            await observe_instance(rotated, observed_sql, output, monkeypatch)
            for change in [
                {"params": params | {"page_size": 20}},
                {"params": params | {"year_from": 2021, "year_to": 2025}},
                {"params": params | {"source_version": 3}},
                {"words": terms(temporary_terms=["other"])},
                {"auth": site.api.headers(33)},
                {"auth": site.api.user},
                {"token": expired},
                {"token": fp},
                {"token": token[:30] + ("x" if token[30] != "x" else "y") + token[31:]},
                {"client": rotated},
            ]:
                args = {"path": LIST, "params": params, "words": words, "token": token} | change
                denied = await rejected(ctx, 409, code="CURSOR_INVALID", **args)
                for private in [PUBLIC, RAW, token, fp, words]:
                    assert private not in denied.text
        async with runtime(site.api, configured(site, ctx.key)) as other:
            await observe_instance(other, observed_sql, output, monkeypatch)
            await asyncio.sleep(1.08)
            # Same source cursor on a revisit retains its identity across instances.
            replay = success(await get(ctx, LIST, params, words=words, client=other))
            wire(ctx, 2, query, size=50)
            assert replay["cursor_fingerprint"] == fp
            await asyncio.sleep(1.08)
            nearly_due = f.encrypt_at_time(
                f.decrypt(token.encode()), int(time.time()) - 885
            ).decode()
            again = await get(ctx, LIST, params, words=words, token=nearly_due, client=other)
            wire(ctx, 3, query, size=50, cursor=RAW)
            assert success(again)["next_cursor"] is None
        await asyncio.sleep(1.08)
        ctx.wire.reply = response(b"private-upstream", 502)
        failure = await get(ctx, LIST, params, words=words, token=token)
        assert failure.status_code == 502
        wire(ctx, 4, query, size=50, cursor=RAW)
        await asyncio.sleep(1.08)
        ctx.wire.reply = response(b'{"hitCount":42}')
        counted = await get(ctx, COUNT, SOURCE, words=words)
        assert success(counted)["hit_count"] == 42
        wire(ctx, 5, query)
        logs = output.getvalue()
        for result in [first, again, failure, counted]:
            operation = "count_literature" if result is counted else "list_literature_results"
            assert any(
                result.headers["x-request-id"] in line
                and operation in line
                and "http_request" in line
                for line in logs.splitlines()
            )
        out, err = capsys.readouterr()
        redis = {key: await site.redis.get(key) async for key in site.redis.scan_iter()}
        assert redis.pop(b"literature:{1}:rate", b"1") == b"1"
        assert redis == initial
        evidence = (
            logs
            + out
            + err
            + caplog.text
            + repr(observed_sql)
            + repr(site.api.calls)
            + repr(site.api.logs)
            + repr(redis)
            + failure.text
        )
        for private in [
            PUBLIC,
            "airway+specimen",
            "airway%20specimen",
            RAW,
            "opaque",
            words,
            token,
            fp,
            expired,
            nearly_due,
            "private-upstream",
            site.api.admin["Cookie"],
        ]:
            assert private not in evidence


async def test_disease_and_source_change_during_query(site):
    async with ready(site) as ctx:
        for step in (1, 2):
            ctx.wire.started.clear()
            gate = asyncio.Event()
            ctx.wire.wait = gate
            ctx.wire.reply = page(PAPER, cursor=RAW)
            path = COUNT if step == 1 else LIST
            params = COPD | {"disease_version": step}
            task = asyncio.create_task(get(ctx, path, params))
            try:
                await asyncio.wait_for(ctx.wire.started.wait(), 4)
                action = "/literature-diseases/1" if step == 1 else ONE
                update = (
                    {"keywords": ["test phrase"], "version": 1}
                    if step == 1
                    else NEW | {"version": 2}
                )
                change = body(
                    await asyncio.wait_for(
                        ctx.client.patch(action, headers=site.api.admin, json=update), 4
                    )
                )
                assert change["version"] == step + 1
            finally:
                gate.set()
                late = await asyncio.wait_for(task, 10)
            body(late, 409, "CONFIG_CHANGED")
            assert "Sample title" not in late.text and RAW not in late.text
            if step == 1:
                await rejected(ctx, 409, params=COPD, code="CONFIG_CHANGED")
                await asyncio.sleep(1.08)
        assert len(ctx.wire.calls) == 3
        assert not (await source(site))["enabled"]
        ctx.wire.wait = None
        ctx.wire.reply = response()
        await asyncio.sleep(1.08)
        body(await probe(site, version=3))
        await enable(site, 3)
        [new] = success(await ctx.client.get(OPTIONS, headers=site.api.admin))["sources"]
        assert new["host"] == "papers.example.org" and not new["is_default"]
        assert "private-path" not in json.dumps(new) and "private-marker" not in json.dumps(new)
        await asyncio.sleep(1.08)
        params = COPD | {"disease_version": 2, "source_version": 4}
        success(await get(ctx, params=params))
        wire(
            ctx,
            4,
            '((TITLE_ABS:"test phrase")' + DEFAULT + ")" + EXCLUDE,
            host="papers.example.org",
        )
