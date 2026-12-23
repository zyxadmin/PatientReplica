"""5A signed file and batch lifecycle, rejection, atomicity and history."""

import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import paused, queued, scan, wait_gate
from ods_retry import done, post, reject
from ods_void import (
    ACTIONS,
    FILE,
    REASON,
    aggregate,
    check_file,
    complete,
    history,
    marks,
    originals,
    recorded,
    submitted,
    unchanged,
    void,
)
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from test_ods_intake import BATCH, audit_failure, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_recovery import change, rows
from test_ods_recovery import private_broker as private_broker

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_guard(api, transport, kind):
    _, receipt = await complete(api, transport, 1)
    key = receipt["batch_id"] if kind == BATCH else receipt["files"][0]["file_id"]
    before = await unchanged(api, transport)
    for bad in (
        {},
        {"void_reason": "　 \t "},
        {"void_reason": "字" * 256},
        {"void_reason": REASON, "voided_by": "1"},
        {"void_reason": REASON, "operator_id": 1},
    ):
        response = await void(api, kind, key, body=bad)
        result(response, 422)
        before[2].append(audit_failure(api, response, ACTIONS[kind]))
    auth = api.auth[2]
    for headers, code in (
        ({}, 401),
        ({"Origin": auth["Origin"], "Cookie": auth["Cookie"]}, 403),
        (auth | {"X-CSRF-Token": "invalid"}, 403),
        (auth | {"Origin": "https://other.example.test"}, 403),
    ):
        result(await void(api, kind, key, headers=headers), code)
    await change(api, "UPDATE admin_users SET status=0 WHERE id=2")
    result(await void(api, kind, key), 401)
    assert before == await unchanged(api, transport)


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_account_revoked_after_auth(api, transport, monkeypatch, kind):
    _, receipt = await complete(api, transport, 1)
    key = receipt["batch_id"] if kind == BATCH else receipt["files"][0]["file_id"]
    before = await unchanged(api, transport)
    auth = api.app.state.auth
    checked = auth.checked_account
    revoked = False

    async def revoke(session, principal):
        nonlocal revoked
        account = await checked(session, principal)
        assert account.id == 2 and not revoked
        await change(api, "UPDATE admin_users SET password_version=password_version+1 WHERE id=2")
        revoked = True
        return account

    monkeypatch.setattr(auth, "checked_account", revoke)
    response = await void(api, kind, key)
    assert revoked
    result(response, 401)
    assert before == await unchanged(api, transport)


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_unknown(api, transport, kind):
    before = await unchanged(api, transport)
    response = await void(api, kind, "18446744073709551615")
    result(response, 404)
    before[2].append(audit_failure(api, response, ACTIONS[kind]))
    assert before == await unchanged(api, transport)


@pytest.mark.parametrize("mode", ["waiting", "running"])
async def test_active_member(api, transport, mode):
    _, receipt = await submitted(api)
    first, second = receipt["files"]
    # Hold the second message unacknowledged until the first file has finished.
    msg1 = queued(transport, first["task_id"])
    msg2 = queued(transport, second["task_id"])
    with worker(transport):
        msg1.reject(requeue=True)
        assert (await done(api, transport, first))["status"] == 2

    async def deny(status):
        assert await rows(api, "SELECT status FROM raw_import_task ORDER BY id") == [
            (2,),
            (status,),
        ]
        before = await unchanged(api, transport)
        for kind, key in ((BATCH, receipt["batch_id"]), (FILE, second["file_id"])):
            response = await void(api, kind, key)
            result(response, 409)
            before[2].append(audit_failure(api, response, ACTIONS[kind]))
            assert before == await unchanged(api, transport)

    if mode == "waiting":
        msg2.reject(requeue=True)
        await deny(0)
    else:
        with paused(transport, "after-block") as gate:
            msg2.reject(requeue=True)
            await wait_gate(transport, gate)
            try:
                await deny(1)
            finally:
                (gate / "release").touch()


@pytest.mark.parametrize("kind", [FILE, BATCH])
async def test_rollback(api, transport, kind):
    _, receipt = await complete(api, transport)
    key = receipt["batch_id"] if kind == BATCH else receipt["files"][0]["file_id"]
    before = await unchanged(api, transport)
    hit = []

    def fail(conn, cursor, sql, params, context, many):
        if (
            sql.lower().replace("`", "").startswith("update raw_file set")
            and "voided_at" in sql.lower()
        ):
            hit.append(cursor.rowcount)
            raise SQLAlchemyError("private-marker")

    event.listen(api.db.sync_engine, "after_cursor_execute", fail)
    try:
        response = await void(api, kind, key)
    finally:
        event.remove(api.db.sync_engine, "after_cursor_execute", fail)
    assert hit and hit[0] > 0, f"no file update before HTTP {response.status_code}"
    assert result(response, 503)["code"] == "ODS_UNAVAILABLE"
    before[2].append(audit_failure(api, response, ACTIONS[kind]))
    assert before == await unchanged(api, transport)


async def test_batch_keeps_earlier_void(api, transport):
    files, receipt = await complete(api, transport, 3)
    bid = receipt["batch_id"]
    a, b, c = [x["file_id"] for x in receipt["files"]]
    assert len(originals(api)) == 3 and set(originals(api).values()) == {data for _, data in files}
    prior = await history(api)
    await aggregate(api, bid, count=3, status=2, ok=15)
    response = await void(api, FILE, a, reason="  " + "甲" * 255 + "  ", uid=1)
    assert result(response) == await check_file(api, a, reason="甲" * 255, uid=1)
    recorded(api, response, FILE, 1)
    await aggregate(api, bid, count=2, status=2, ok=11)
    old, *valid = await marks(api)
    assert all(r.active_hash == r.file_hash and r.voided_at is None for r in valid)
    response = await void(api, BATCH, bid)
    assert result(response) == await aggregate(api, bid, count=0, status=6, ok=0)
    recorded(api, response, BATCH)
    keep, left, right = await marks(api)
    assert keep == old and left.voided_at == right.voided_at
    for fid in (b, c):
        await check_file(api, fid)
    assert prior == await history(api)
    listing = result(await api.get(f"{BATCH}/{bid}/files"))
    assert {x["id"] for x in listing["items"] if x["voided_at"]} == {a, b, c}
    before = await unchanged(api, transport)
    for kind, key in ((FILE, a), (FILE, b), (BATCH, bid)):
        response = await void(api, kind, key, reason="different")
        result(response, 409)
        before[2].append(audit_failure(api, response, ACTIONS[kind]))
    assert before == await unchanged(api, transport)


async def test_file_preserves_history_and_releases_hash(api, transport):
    async with reject(api.db, (6,)):
        files, receipt = await submitted(api, 1)
        entry = receipt["files"][0]
        with worker(transport):
            assert (await done(api, transport, entry))["status"] == 3
    fid, bid = entry["file_id"], receipt["batch_id"]
    await aggregate(api, bid, count=1, status=3, ok=3, failed=1)
    path = f"/files/{fid}"
    sheets = result(await api.get(path + "/sheets"))["items"]
    assert {s["sheet_type"] for s in sheets} == {"BUSINESS", "DICTIONARY"}
    routes = [
        path + "/tasks",
        path + "/sheets",
        path + "/field-dictionary",
        "/import-tasks/" + entry["task_id"],
    ]
    routes += [f"/sheets/{s['id']}/records" for s in sheets]
    views = [result(await api.get(route)) for route in routes]
    assert views[2]["items"] and all(p["items"] for p in views[-2:])
    issues = result(await api.get("/import-errors", file_id=fid))["items"]
    assert any(e["retryable"] for e in issues)
    prior = await history(api)
    response = await void(api, FILE, fid)
    info = result(response)
    assert info == await check_file(api, fid)
    assert (info["status"], info["success_rows"], info["failed_rows"]) == (3, 3, 1)
    recorded(api, response, FILE)
    assert [result(await api.get(route)) for route in routes] == views
    after = result(await api.get("/import-errors", file_id=fid))["items"]
    assert after == [e | {"retryable": False} for e in issues]
    for issue in after:
        assert not result(await api.get("/import-errors/" + issue["id"]))["retryable"]
    await aggregate(api, bid, count=0, status=6, ok=0)
    before = await unchanged(api, transport)
    for action in ("rescan", "retry-failed-rows"):
        response = await post(api, entry, action=action)
        result(response, 409)
        before[2].append(
            audit_failure(
                api, response, "ods.rescan_file" if action == "rescan" else "ods.retry_failed_rows"
            )
        )
    await scan(transport)
    assert before == await unchanged(api, transport) and transport.queue.qsize() == 0
    assert result(await api.upload(*files), 202) == receipt
    assert await history(api) == prior and transport.queue.qsize() == 0
    fresh = result(await api.upload(*files, key="replacement"), 202)
    replacement = fresh["files"][0]
    assert (
        fresh["batch_id"] != bid and replacement["file_id"] != fid and fresh["accepted_count"] == 1
    )
    old, new = await marks(api)
    assert old.active_hash is None and old.file_hash == new.active_hash == new.file_hash
    assert len(originals(api)) == 2 and set(originals(api).values()) == {files[0][1]}
    assert result(await api.upload(*files), 202) == receipt
    assert transport.queue.qsize() == 1
