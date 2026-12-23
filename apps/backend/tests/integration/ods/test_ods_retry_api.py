"""Signed administrative requests, action advice and observable rejection effects."""

import asyncio
import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import (
    admit,
    child,
    existing,
    normalized,
    paused,
    retained,
    snapshot,
    wait_gate,
)
from ods_retry import accept, done, initial, post, reject, totals
from ods_retry_jobs import formula_book
from ods_workbooks import workbook
from test_ods_intake import api as api
from test_ods_intake import audit_failure, result
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_interruption import timed_out
from test_ods_recovery import change, rows, status
from test_ods_recovery import private_broker as private_broker
from test_ods_worker import expect_counts

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


async def advice(api, entry, action, reason):
    file = result(await api.get("/files/" + entry["file_id"]))
    assert file["latest_task_id"] == entry["task_id"]
    assert (file["recommended_action"], file["action_block_reason"]) == (action, reason)


async def flags(api, entry, retryable):
    page = result(await api.get("/import-errors", file_id=entry["file_id"]))
    assert len(page["items"]) == page["total"] > 0
    actual = []
    for item in page["items"]:
        detail = result(await api.get("/import-errors/" + item["id"]))
        assert all(detail[k] == v for k, v in item.items())
        if detail["retryable"]:
            assert detail["severity"] == 1 and detail["error_level"] == 3
            assert detail["status"] == 0 and detail["error_code"] == "ROW_WRITE_FAILED"
            actual.append((detail["sheet_id"], detail["row_no"]))
    assert sorted(n for _, n in actual) == sorted(retryable)
    return actual


async def refusal(api, stack, entry, code=409, **kwargs):
    before = await snapshot(api)
    depth = stack.queue.qsize()
    events = list(api.events)
    files = {p.name: p.read_bytes() for p in api.root.iterdir()}
    response = await post(api, entry, **kwargs)
    if kwargs.get("action") == "rescan":
        print(
            "guarded rescan", response.status_code, "queue before/after", depth, stack.queue.qsize()
        )
    assert before == await snapshot(api) and stack.queue.qsize() == depth
    if code not in (401, 403):
        action = "ods.rescan_file" if kwargs.get("action") == "rescan" else "ods.retry_failed_rows"
        events.append(audit_failure(api, response, action))
    assert events == api.events and {p.name: p.read_bytes() for p in api.root.iterdir()} == files
    return result(response, code)


@pytest.mark.parametrize(
    "state,action,reason",
    [
        ("waiting", None, "ACTIVE_TASK"),
        ("timeout", "RESCAN", None),
        ("warning", None, "NO_ACTION"),
        ("mapping", None, "STRUCTURE_ERROR"),
        ("partial", None, "STRUCTURE_ERROR"),
        ("resource", None, "RESOURCE_LIMIT"),
        ("void", None, "VOIDED"),
        ("missing", None, "ORIGINAL_INVALID"),
        ("dictionary", "RESCAN", None),
        ("ready", "RETRY_FAILED_ROWS", None),
        ("incomplete", "RESCAN", None),
        ("conflict", None, "CONTENT_CONFLICT"),
    ],
)
async def test_advice(api, transport, state, action, reason):
    if state == "waiting":
        entry = await admit(api)
    elif state == "timeout":
        entry = await timed_out(api, transport)
    elif state in ("mapping", "partial", "warning", "resource"):
        if state == "resource":
            transport.env["ODS_MAX_EXPANDED_BYTES"] = "1"
        with worker(transport):
            entry = await admit(api, workbook(defect=state))
            task = await done(api, transport, entry)
        assert task["status"] == {"mapping": 4, "partial": 3, "warning": 2, "resource": 4}[state]
    elif state == "dictionary":
        async with reject(api.db, [3], prefix="D9"):
            with worker(transport):
                entry = await admit(api)
                task = await done(api, transport, entry)
        assert not task["scan_complete"] and task["status"] == 4
        assert await rows(api, "SELECT open_row_no FROM raw_import_error") == [(3,)]
    elif state == "incomplete":
        with paused(transport, "read-fault") as root:
            entry = await admit(api)
            await wait_gate(transport, root)
            (root / "release").touch()
            task = await done(api, transport, entry)
        assert task["status"] == 3 and not task["scan_complete"]
    elif state == "missing":
        entry = await admit(api)
        (path,) = api.root.iterdir()
        path.rename(api.root.parent / "absent")
        with worker(transport):
            task = await done(api, transport, entry)
        assert task["status"] == 4
    else:
        entry = await initial(api, transport)
        if state == "void":
            await change(
                api,
                """UPDATE raw_file SET voided_by=1,voided_at=UTC_TIMESTAMP(6),
              void_reason='private-marker'""",
            )
        if state == "conflict":
            await change(
                api,
                """UPDATE raw_import_error SET error_level=1,
                    error_code='ODS_CONTENT_CONFLICT',sheet_id=NULL,row_no=NULL
                    WHERE open_row_no=6""",
            )
    before = await snapshot(api)
    if state not in ("waiting", "timeout"):
        await flags(api, entry, [6] if state == "ready" else [])
    await advice(api, entry, action, reason)
    assert await snapshot(api) == before


@pytest.mark.parametrize(
    "state",
    [
        "waiting",
        "processing",
        "success",
        "structure",
        "timeout",
        "void",
        "missing",
        "tampered",
        "no_target",
        "wrong_type",
        "incomplete",
        "dict_row",
        "invalid_sheet",
        "unrecognized",
    ],
)
async def test_reject(api, transport, state):
    if state == "processing":
        with paused(transport, "prescan") as root:
            entry = await admit(api)
            await wait_gate(transport, root)
            await refusal(api, transport, entry)
        return
    if state == "waiting":
        entry = await admit(api)
    elif state == "timeout":
        entry = await timed_out(api, transport)
    elif state == "dict_row":
        async with reject(api.db, [3], prefix="D9"):
            with worker(transport):
                entry = await admit(api)
                task = await done(api, transport, entry)
        assert not task["scan_complete"]
        assert await rows(api, "SELECT open_row_no FROM raw_import_error") == [(3,)]
    elif state in ("success", "structure"):
        with worker(transport):
            entry = await admit(api, workbook(defect="mapping" if state == "structure" else None))
            task = await done(api, transport, entry)
        assert task["status"] == (2 if state == "success" else 4)
    else:
        entry = await initial(api, transport)
        if state == "void":
            await change(
                api,
                """UPDATE raw_file SET voided_at=UTC_TIMESTAMP(6),
               voided_by=1,void_reason='private-marker'""",
            )
        elif state in ("missing", "tampered"):
            (path,) = api.root.iterdir()
            if state == "missing":
                path.rename(api.root.parent / "missing")
            else:
                raw = path.read_bytes()
                path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        elif state == "no_target":
            await change(api, "UPDATE raw_import_error SET status=1 WHERE open_row_no=6")
        elif state == "wrong_type":
            await change(api, "UPDATE raw_file SET file_type='XLS'")
        elif state == "incomplete":
            await change(api, "UPDATE raw_file SET scan_complete=0")
        elif state == "invalid_sheet":
            await change(api, "UPDATE raw_file_sheet SET scan_complete=0 WHERE sheet_no=1")
        elif state == "unrecognized":
            await change(
                api, "UPDATE raw_import_error SET error_code='UNKNOWN' WHERE open_row_no=6"
            )
    await refusal(api, transport, entry)
    if state in ("incomplete", "dict_row", "invalid_sheet", "unrecognized"):
        await flags(api, entry, [])


async def test_permissions(api, transport):
    entry = await initial(api, transport)
    auth = api.auth[2]
    for headers, code in (
        ({}, 401),
        ({"Cookie": auth["Cookie"], "Origin": auth["Origin"]}, 403),
        (auth | {"Origin": "https://other.example.test"}, 403),
    ):
        await refusal(api, transport, entry, code, headers=headers)
    await change(api, "UPDATE admin_users SET status=0 WHERE id=2")
    await refusal(api, transport, entry, 401)


@pytest.mark.parametrize(
    "bad,code",
    [
        ("missing", 404),
        ("0", 422),
        ("18446744073709551616", 422),
        ("stale", 409),
        ("disabled", 503),
    ],
)
async def test_preconditions(api, transport, bad, code):
    entry = await initial(api, transport)
    expected = bad
    if bad == "missing":
        entry = dict(entry, file_id="18446744073709551615")
        expected = None
    if bad == "stale":
        expected = str(int(entry["task_id"]) + 1)
    if bad == "disabled":
        cfg = api.app.state.settings
        # Starlette State stores dynamic attributes outside the instance __dict__.
        try:
            api.app.state.settings = cfg.model_copy(update={"ods_dispatch_enabled": False})
            await refusal(api, transport, entry, code)
            await advice(api, entry, None, "NOT_READY")
            await flags(api, entry, [])
        finally:
            api.app.state.settings = cfg
        return
    await refusal(api, transport, entry, code, expected=expected)


async def test_same_position_all_failed(api, transport):
    raw = formula_book(same_row=True)
    async with reject(api.db, [3]):
        with worker(transport):
            first = await admit(api, raw)
            original = await done(api, transport, first)
    expect_counts(original, 4, 2, 0, 2)
    assert original["scan_complete"]
    file = result(await api.get("/files/" + first["file_id"]))
    expect_counts(file, 4, 2, 0, 2)
    assert file["scan_complete"]
    old = await existing(api, first)
    targets = await rows(
        api,
        """SELECT e.id,e.sheet_id,e.open_row_no,s.sheet_name
           FROM raw_import_error e JOIN raw_file_sheet s ON e.sheet_id=s.id
           WHERE e.open_row_no IS NOT NULL AND s.sheet_type='BUSINESS'
           AND e.task_id=:tid ORDER BY s.sheet_no""",
        tid=int(first["task_id"]),
    )
    assert [(r.sheet_name, r.open_row_no) for r in targets] == [("甲表", 3), ("乙表", 3)]
    assert len({r.sheet_id for r in targets}) == 2
    actual = await flags(api, first, [3, 3])
    assert set(actual) == {(str(r.sheet_id), 3) for r in targets}
    await advice(api, first, "RETRY_FAILED_ROWS", None)
    new = await accept(api, transport, first, 2)
    with worker(transport):
        expect_counts(await done(api, transport, new), 2, 2, 2, 0)
        control = await admit(api, raw, key="reference", org="2")
        expect_counts(await done(api, transport, control), 2, 2, 2, 0)
    await retained(api, new, old)
    assert await normalized(api, new) == await normalized(api, control)
    inserted = (await existing(api, new))[1] - old[1]
    assert len(inserted) == 2
    assert {(r[1], r[2], r[3]) for r in inserted} == {
        (r.sheet_id, 3, int(new["task_id"])) for r in targets
    }
    for target in targets:
        assert await rows(
            api,
            """SELECT sheet_id,row_no,status,resolved_task_id,resolved_at IS NOT NULL
            FROM raw_import_error WHERE id=:eid""",
            eid=target.id,
        ) == [(target.sheet_id, 3, 1, int(new["task_id"]), 1)]
    assert await status(api, first["task_id"]) == original
    await flags(api, new, [])
    await advice(api, new, None, "NO_ACTION")


async def test_rescan_current_predecessor(api, transport):
    entry = await timed_out(api, transport)
    prior = await status(api, entry["task_id"])
    file = result(await api.get("/files/" + entry["file_id"]))
    assert file["latest_task_id"] == entry["task_id"]
    assert file["recommended_action"] == "RESCAN" and file["action_block_reason"] is None
    response = await post(api, entry, action="rescan", expected=file["latest_task_id"])
    job = result(response, 202)
    new = await child(api, transport, entry, actor=2)
    assert job["id"] == new["task_id"] and job["task_type"] == 2
    assert job["file_id"] == entry["file_id"] and job["parent_task_id"] == entry["task_id"]
    (log,) = [e for e in api.events if e.request_id == response.headers["x-request-id"]]
    assert log.action == "ods.rescan_file" and log.operator_id == 2 and log.success
    with worker(transport):
        expect_counts(await done(api, transport, new), 2, 4, 4, 0)
    await totals(api, new, 2, 4, 0)
    assert await status(api, entry["task_id"]) == prior
    assert transport.queue.qsize() == 0
    await refusal(api, transport, entry, action="rescan", expected=file["latest_task_id"])


@pytest.mark.parametrize("bad", ["0", "18446744073709551616", "stale"])
async def test_rescan_predecessor(api, transport, bad):
    entry = await timed_out(api, transport)
    expected = str(int(entry["task_id"]) + 1) if bad == "stale" else bad
    await refusal(
        api, transport, entry, 409 if bad == "stale" else 422, action="rescan", expected=expected
    )


async def test_active_advice_and_history(api, transport):
    entry = await initial(api, transport)
    await flags(api, entry, [6])
    new = await accept(api, transport, entry, 1)
    await flags(api, new, [])
    await advice(api, new, None, "ACTIVE_TASK")
    await refusal(api, transport, new)
    await refusal(api, transport, new, action="rescan")
    with worker(transport):
        expect_counts(await done(api, transport, new), 2, 1, 1, 0)
    await advice(api, new, None, "NO_ACTION")
    await flags(api, new, [])
    await refusal(api, transport, new)


async def test_parallel_and_late_replay(api, transport):
    entry = await initial(api, transport)
    old = await status(api, entry["task_id"])
    args = {"expected": entry["task_id"]}
    replies = await asyncio.gather(
        post(api, entry, **args),
        post(api, entry, **args),
        post(api, entry, action="rescan", **args),
    )
    assert sorted(r.status_code for r in replies[:2]) == [202, 409]
    result(replies[2], 409)
    success, conflict = sorted(replies[:2], key=lambda r: r.status_code)
    result(conflict, 409)
    # Model a client timeout: recover the identity only from history.
    history = result(await api.get("/files/" + entry["file_id"] + "/tasks"))
    assert history["total"] == 2
    (job,) = [t for t in history["items"] if t["id"] != entry["task_id"]]
    assert job["parent_task_id"] == entry["task_id"] and job["task_type"] == 1
    assert result(success, 202)["id"] == job["id"]
    (event,) = [e for e in api.events if e.action == "ods.retry_failed_rows" and e.success]
    audit_failure(api, conflict, "ods.retry_failed_rows")
    audit_failure(api, replies[2], "ods.rescan_file")
    assert len([e for e in api.events if e.action == "ods.retry_failed_rows"]) == 2
    assert event.request_id == success.headers["x-request-id"] and event.operator_id == 2
    assert transport.queue.qsize() == 1
    new = dict(entry, task_id=job["id"])
    async with reject(api.db, [6]):
        with worker(transport):
            expect_counts(await done(api, transport, new), 4, 1, 0, 1)
    await refusal(api, transport, entry, **args)
    assert await status(api, entry["task_id"]) == old
    await advice(api, new, "RETRY_FAILED_ROWS", None)
    await flags(api, new, [6])
    assert await rows(api, "SELECT COUNT(*) FROM raw_import_error WHERE severity=1") == [(1,)]
    last = await accept(api, transport, new, 1)
    with worker(transport):
        expect_counts(await done(api, transport, last), 2, 1, 1, 0)
    await totals(api, last, 2, 4, 0)
