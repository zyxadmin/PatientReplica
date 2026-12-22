"""Trace contract through the real account reader, ASGI and disposable MySQL 8.4."""

import logging
from copy import deepcopy
from datetime import timedelta

import pytest
from ods_trace import (
    COPY,
    FILE,
    LABEL,
    MID,
    NUMBER,
    PID,
    PRIVATE,
    checked,
    encode,
    headers,
    records,
    seed_file,
    seed_sheet,
    summary,
)
from ods_trace import seeded as seeded
from ods_trace import trace as trace
from sqlalchemy import event, insert, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.util import await_only
from test_ods_intake import keys as keys

from app.core.logging import JsonFormatter, logger
from app.modules.ods import import_repository, import_service
from app.modules.ods.model import ImportErrorRow, ImportTask, RawFile, RawRecord
from app.modules.ods.workbook import Row, Tab

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
PATH = "/sheets/91/records"


async def test_unfiltered_history_and_fixture(seeded):
    c = seeded.c
    ordinary = checked(await c.get("/files/17"))
    assert not ordinary.get("patient_trace") and ordinary["success_rows"] == 19
    page = checked(await c.get(PATH, params={"limit": 2}))
    assert [(r["row_no"], r["raw_data"]) for r in page["items"]] == [
        (3, [PID, "other", "", PID]),
        (4, COPY),
    ]
    more = checked(await c.get(PATH, params={"cursor": page["next_cursor"]}))
    assert more["items"][0]["row_no"] == 25
    at = checked(await c.get(PATH, params={"start_row": 899, "column_nos": [4, 1]}))
    assert at["items"][0]["raw_data"] == ["A", PRIVATE]
    assert checked(await c.get("/sheets/51/records"))["items"][0]["raw_data"] == ["A", PID]
    assert all(s.lstrip().startswith("select") for s, _ in seeded.sql)


async def test_stats_domains_sql_and_scope(seeded):
    c = seeded.c
    t = await summary(c)
    assert t["matched_total"] == 4 and t["complete"] is True and t["warnings"] == []
    assert [
        (s["sheet_id"], s["sheet_no"], s["sheet_name"], s["data_domain"], s["matched_count"])
        for s in t["sheets"]
    ] == [
        ("91", 2, "中列", "共享域", 3),
        ("35", 3, "末列", "共享域", 1),
        ("22", 4, "首列", "独立域", 0),
    ]
    assert all(s["queryable"] is True and s["reason"] is None for s in t["sheets"])
    assert [(d["data_domain"], d["matched_count"], d["complete"]) for d in t["domains"]] == [
        ("共享域", 4, True),
        ("独立域", 0, True),
    ]
    sql = [(s, n) for s, n in seeded.sql if "raw_data_record" in s]
    assert any(("count(" in s or "sum(" in s) and "json" in s for s, _ in sql)
    assert all(n <= 4 and " like " not in s for s, n in sql)
    assert all(s.lstrip().startswith("select") for s, _ in seeded.sql)
    for fid in (18, 19, 20):
        other = await summary(c, fid)
        assert other["matched_total"] == 1
        cursor = other["sheets"][0]["first_cursor"]
        page = checked(await records(c, 100 + fid, cursor, fid=fid))
        assert [r["raw_data"] for r in page["items"]] == [["other", PID, str(fid), None]]


@pytest.mark.parametrize(
    ("number", "positions"),
    [
        ("not-found", []),
        (PID.lower(), [53]),
        (PID[2:], [54]),
        (PID + " ", [55]),
        (" " + PID, [56]),
        ("null", [59]),
        ("0007", [60]),
        ("7", [61]),
        ('Q"\\字', [62]),
        ("B", []),
    ],
    ids=[
        "none",
        "case",
        "prefix",
        "trailing",
        "leading",
        "literal-null",
        "zeros",
        "digit",
        "quoted",
        "first",
    ],
)
async def test_exact_strings(seeded, number, positions):
    t = await summary(seeded.c, number=number)
    assert [s["matched_count"] for s in t["sheets"]] == [len(positions), 0, int(number == "B")]
    assert t["complete"] and t["matched_total"] == len(positions) + int(number == "B")
    if positions:
        page = checked(await records(seeded.c, 91, t["sheets"][0]["first_cursor"], number=number))
        assert [(r["row_no"], r["raw_data"][1]) for r in page["items"]] == [(positions[0], number)]


async def test_paging_and_projection(seeded):
    c = seeded.c
    middle, last, _ = (await summary(c))["sheets"]
    cursor = middle["first_cursor"]
    assert cursor
    seeded.sql.clear()
    first = checked(await records(c, 91, cursor, limit=2))
    assert (
        first["sheet_id"] == "91"
        and first["sheet_name"] == "中列"
        and first["data_domain"] == "共享域"
    )
    assert first["headers"] == MID and first["header_merges"] == ["A1:B1"]
    assert [(x["column_no"], x["field_name"], x["category"]) for x in first["columns"]] == [
        (1, "来源", "基础"),
        (2, LABEL, "基础"),
        (3, "值", "结果"),
        (4, "值", "结果"),
    ]
    assert [(r["row_no"], r["raw_data"]) for r in first["items"]] == [
        (4, COPY),
        (25, ["B", PID, "", PRIVATE]),
    ]
    sql = [(s, n) for s, n in seeded.sql if "raw_data_record" in s]
    assert any("json" in s and "limit" in s and "order by" in s and "row_no" in s for s, _ in sql)
    assert all(n <= 3 and " like " not in s for s, n in sql)
    assert all(s.lstrip().startswith("select") for s, _ in seeded.sql)
    assert first["next_cursor"] and first["next_cursor"] != cursor
    end = checked(await records(c, 91, first["next_cursor"], limit=2))
    assert [(r["row_no"], r["raw_data"]) for r in end["items"]] == [(900, COPY)]
    assert end["next_cursor"] is None
    tail = checked(await records(c, 35, last["first_cursor"]))
    assert [(r["row_no"], r["raw_data"]) for r in tail["items"]] == [(8, ["K", PID])]
    cols = {"column_nos": [4, 1], "limit": 1}
    part = checked(await records(c, 91, cursor, **cols))
    assert part["headers"] == MID and part["header_merges"] == ["A1:B1"]
    assert [x["column_no"] for x in part["columns"]] == [1, 4]
    assert [r["raw_data"] for r in part["items"]] == [["A", PRIVATE]]
    second = checked(await records(c, 91, part["next_cursor"], **cols))
    assert [(r["row_no"], r["raw_data"]) for r in second["items"]] == [(25, ["B", PRIVATE])]
    checked(await records(c, 91, part["next_cursor"], column_nos=[2]), 422)


@pytest.mark.parametrize("invalid", ["", " ", "%%%", "_w", "Y", "ICAg"])
async def test_invalid_header_never_falls_back(seeded, invalid):
    for path, h in [("/files/17", {}), (PATH, {FILE: "17"})]:
        response = await seeded.c.get(path, headers=h | {NUMBER: invalid})
        assert response.status_code == 422
        checked(response, 422)


async def test_partial_duplicate_and_ordinary_inputs(seeded):
    c = seeded.c
    for h in [headers(), {FILE: "17"}, headers(fid=17)]:
        response = await c.get(PATH, headers=h)
        assert response.status_code == 422
        checked(response, 422)
    double = [(NUMBER, encode(PID)), (NUMBER, encode("B"))]
    checked(await c.get("/files/17", headers=double), 422)
    ordinary = checked(await c.get(PATH, params={"limit": 1}))["next_cursor"]
    checked(await records(c, 91, ordinary), 422)


async def rejected_before_read(api, sid, token, status, **options):
    api.sql.clear()
    error = checked(await records(api.c, sid, token, **options), status)
    assert api.sql and not any("raw_data_record" in s for s, _ in api.sql)
    if status == 409:
        assert error["code"] == "ODS_CURSOR_EXPIRED"


async def test_cursor_binding(seeded):
    c = seeded.c
    start = (await summary(c))["sheets"][0]["first_cursor"]
    follow = checked(await records(c, 91, start, limit=1))["next_cursor"]
    assert start and follow
    for token in (start, follow):
        assert PID not in token and encode(PID) not in token and PRIVATE not in token
        await rejected_before_read(seeded, 91, token, 422, number="0007")
        await rejected_before_read(seeded, 35, token, 422)
        checked(await records(c, 91, token, start_row=4), 422)
        checked(await records(c, 91, token + "X"), 422)
        for h in ({}, headers(), {FILE: "17"}):
            checked(await c.get(PATH, headers=h, params={"cursor": token}), 422)
        for sid, fid in [(91, 18), (118, 17), (51, 17), (999, 17)]:
            await rejected_before_read(seeded, sid, token, 404, fid=fid)
        await rejected_before_read(seeded, 118, token, 422, fid=18)
        checked(
            await c.get(
                PATH,
                headers=[(NUMBER, encode(PID)), (FILE, "17"), (FILE, "18")],
                params={"cursor": token},
            ),
            422,
        )


async def fill_gap(seeded):
    async with seeded.db.begin() as db:
        await db.execute(
            insert(RawRecord).values(
                file_id=17, batch_id=15, task_id=17, sheet_id=91, row_no=10, raw_data=COPY
            )
        )
        for table, key in [("raw_file_sheet", 91), ("raw_file", 17)]:
            await db.execute(
                text(
                    f"UPDATE {table} SET success_rows=success_rows+1,"
                    "total_rows=total_rows+1 WHERE id=:id"
                ),
                {"id": key},
            )


async def test_stale_after_committed_gap_fill(seeded):
    c = seeded.c
    start = (await summary(c))["sheets"][0]["first_cursor"]
    follow = checked(await records(c, 91, start, limit=2))["next_cursor"]
    await fill_gap(seeded)
    for old in (start, follow):
        await rejected_before_read(seeded, 91, old, 409)
    new = await summary(c)
    assert new["matched_total"] == 5
    page = checked(await records(c, 91, new["sheets"][0]["first_cursor"]))
    assert [r["row_no"] for r in page["items"]] == [4, 10, 25, 900]


async def test_commit_during_summary(seeded):
    # A real second transaction commits after the file is first read.
    changed = False
    engine = seeded.db.sync_engine

    def overlap(conn, cursor, statement, params, context, many):
        nonlocal changed
        sql = statement.lower()
        if not changed and sql.startswith("select") and "raw_file" in sql:
            changed = True
            await_only(fill_gap(seeded))

    event.listen(engine, "after_cursor_execute", overlap)
    try:
        old = checked(await seeded.c.get("/files/17", headers=headers()))
    finally:
        event.remove(engine, "after_cursor_execute", overlap)
    assert changed and old["success_rows"] == 19
    current = checked(await seeded.c.get("/files/17", headers=headers()))
    assert current["success_rows"] == 20
    assert old.get("patient_trace") and old["patient_trace"]["matched_total"] == 4
    assert current["patient_trace"]["matched_total"] == 5
    stale = old["patient_trace"]["sheets"][0]["first_cursor"]
    await rejected_before_read(seeded, 91, stale, 409)


@pytest.mark.parametrize("patient", [False, True], ids=["ordinary", "patient"])
async def test_detail_snapshot_during_commit(seeded, patient):
    c = seeded.c
    changed = False
    engine = seeded.db.sync_engine
    if patient:
        token = (await summary(c))["sheets"][0]["first_cursor"]
    else:
        token = checked(await c.get(PATH, params={"limit": 1}))["next_cursor"]
    assert token
    seeded.sql.clear()

    def overlap(conn, cursor, statement, params, context, many):
        nonlocal changed
        sql = statement.lower()
        if not changed and sql.startswith("select") and "raw_data_record" in sql:
            assert any("raw_file_sheet" in q for q, _ in seeded.sql)
            changed = True
            await_only(fill_gap(seeded))

    event.listen(engine, "before_cursor_execute", overlap)
    try:
        if patient:
            page = checked(await records(c, 91, token))
        else:
            page = checked(await c.get(PATH, params={"cursor": token}))
    finally:
        event.remove(engine, "before_cursor_execute", overlap)
    assert changed
    numbers = [r["row_no"] for r in page["items"]]
    assert 10 not in numbers and numbers[:2] == [4, 25]
    if patient:
        assert numbers == [4, 25, 900] and page["next_cursor"] is None
        await rejected_before_read(seeded, 91, token, 409)
    else:
        assert (
            checked(await c.get(PATH, params={"cursor": token}), 409)["code"]
            == "ODS_CURSOR_EXPIRED"
        )
    now = checked(await c.get(PATH, params={"start_row": 10, "limit": 1}))
    assert now["items"][0]["row_no"] == 10


@pytest.mark.parametrize("patient", [False, True], ids=["ordinary", "patient"])
async def test_retry_replaces_failure_without_changing_total(trace, patient):
    # Use the actual retry write and finish transactions with a synthetic failed position.
    async with trace.db.begin() as db:
        await seed_file(db, 17, 15, 1, status=3, count=3, sheets=1)
        await seed_sheet(
            db, 17, 15, 91, 1, "中列", "共享域", MID, [(4, COPY), (25, COPY), (900, COPY)], status=3
        )
        for table, key in [
            ("raw_file_sheet", 91),
            ("raw_file", 17),
            ("raw_import_task", 17),
            ("raw_import_batch", 15),
        ]:
            await db.execute(
                text(
                    f"UPDATE {table} SET status=3,total_rows=4,success_rows=3,"
                    "failed_rows=1 WHERE id=:id"
                ),
                {"id": key},
            )
        await db.execute(
            insert(ImportErrorRow).values(
                file_id=17,
                sheet_id=91,
                task_id=17,
                error_level=3,
                severity=1,
                row_no=10,
                error_stage="WRITE",
                error_code="ROW_WRITE_FAILED",
                error_message="虚构失败行",
            )
        )
    c = trace.c
    before = checked(await c.get("/files/17"))
    assert (before["total_rows"], before["success_rows"], before["failed_rows"]) == (4, 3, 1)
    if patient:
        initial = await summary(c)
        assert not initial["complete"] and initial["matched_total"] == 3
        start = initial["sheets"][0]["first_cursor"]
        first = checked(await records(c, 91, start, limit=2))
        assert [r["row_no"] for r in first["items"]] == [4, 25]
        assert first["next_cursor"]
    async with trace.sessions.begin() as db:
        file = await db.get(RawFile, 17)
        parent = await db.get(ImportTask, 17)
        tid = await import_repository.enqueue_successor(db, file, parent, 1, targets=1)
        assert tid != 17
    async with trace.sessions.begin() as db:
        assert await import_repository.claim(db, tid, timedelta(minutes=3))
    job = import_repository.Execution(15, 17, tid, 1)
    tab = Tab("中列", "synthetic", headers=MID, patient=2)
    await import_service.store(
        trace.sessions, job, 91, tab, (Row(10, ["补行", PID, "", PRIVATE], {}),), 0
    )
    await import_service.finish(trace.sessions, job, True, None)
    after = checked(await c.get("/files/17"))
    assert (after["total_rows"], after["success_rows"], after["failed_rows"]) == (4, 4, 0)
    assert after["latest_task_id"] == str(tid) and after["status"] == 2
    async with trace.db.connect() as db:
        rows = await db.execute(
            text("SELECT row_no,task_id FROM raw_data_record WHERE sheet_id=91 ORDER BY row_no")
        )
        assert rows.all() == [(4, 17), (10, tid), (25, 17), (900, 17)]
        assert (
            await db.scalar(
                text(
                    "SELECT resolved_task_id FROM raw_import_error "
                    "WHERE sheet_id=91 AND row_no=10 AND status=1"
                )
            )
            == tid
        )
    if patient:
        for old in (start, first["next_cursor"]):
            await rejected_before_read(trace, 91, old, 409)
        fresh = await summary(c)
        assert fresh["complete"] and fresh["matched_total"] == 4
        assert fresh["sheets"][0]["matched_count"] == 4
        page = checked(await records(c, 91, fresh["sheets"][0]["first_cursor"]))
    else:
        page = checked(await c.get(PATH))
    assert [(r["row_no"], r["raw_data"]) for r in page["items"]] == [
        (4, COPY),
        (10, ["补行", PID, "", PRIVATE]),
        (25, COPY),
        (900, COPY),
    ]
    assert page["next_cursor"] is None


async def test_independent_foreign_keys_cannot_mix_files(seeded):
    # Separate FKs allow these inconsistent legacy coordinates. Neither row belongs.
    async with seeded.db.begin() as db:
        await db.execute(
            insert(RawRecord),
            [
                dict(file_id=fid, batch_id=bid, task_id=fid, sheet_id=91, row_no=n, raw_data=COPY)
                for fid, bid, n in [(18, 15, 5), (17, 16, 6)]
            ],
        )
    t = await summary(seeded.c)
    assert t["matched_total"] == 4
    page = checked(await records(seeded.c, 91, t["sheets"][0]["first_cursor"]))
    assert [r["row_no"] for r in page["items"]] == [4, 25, 900]


async def test_bad_headers_and_domain_subtotal(seeded):
    async with seeded.db.begin() as db:
        for sid, fields in [(31, ["来源", "编号"]), (32, [LABEL, LABEL]), (33, [])]:
            await seed_sheet(
                db,
                17,
                15,
                sid,
                sid - 26,
                f"异常{sid}",
                "共享域",
                [["组"] * len(fields), fields],
                [],
                status=4,
            )
        # Real import can retain a valid identifier label when another mapping is invalid.
        await seed_sheet(db, 17, 15, 34, 8, "映射异常", None, MID, [], status=4)
        await db.execute(
            insert(ImportErrorRow).values(
                file_id=17,
                sheet_id=34,
                task_id=17,
                error_level=2,
                severity=1,
                error_stage="HEADER",
                error_code="INVALID_LAYOUT",
                error_message="虚构映射错误",
            )
        )
        await db.execute(text("UPDATE raw_file SET status=3,sheet_count=8 WHERE id=17"))
    t = await summary(seeded.c)
    assert t["complete"] is False and t["warnings"] and t["matched_total"] == 4
    assert [s["sheet_id"] for s in t["sheets"]] == ["91", "35", "22", "31", "32", "33", "34"]
    for s in t["sheets"][3:]:
        assert s["queryable"] is False and s["matched_count"] is None
        assert s["reason"] and s["first_cursor"] is None
    assert t["sheets"][-1]["data_domain"] is None
    assert [(d["data_domain"], d["matched_count"], d["complete"]) for d in t["domains"]] == [
        ("共享域", 4, False),
        ("独立域", 0, True),
    ]


@pytest.mark.parametrize(
    ("state", "void"), [(0, False), (1, False), (3, False), (2, True), (5, False), (4, False)]
)
async def test_file_states(trace, state, void):
    has_rows = state in (1, 2, 3)
    async with trace.db.begin() as db:
        await seed_file(
            db,
            17,
            15,
            1,
            status=state,
            count=int(has_rows),
            sheets=int(state not in (0, 4)),
            void=void,
        )
        if state not in (0, 4):
            await seed_sheet(
                db,
                17,
                15,
                91,
                1,
                "中列",
                "共享域",
                MID,
                [(4, COPY)] if has_rows else [],
                status=state,
            )
    detail = checked(await trace.c.get("/files/17", headers=headers()))
    assert detail["status"] == state and bool(detail["voided_at"]) == void
    assert detail.get("patient_trace") is not None
    t = detail["patient_trace"]
    assert t["matched_total"] == int(has_rows)
    assert t["complete"] == (state in (2, 5))
    if state not in (2, 5):
        assert t["warnings"]
    if has_rows:
        assert t["domains"][0]["complete"] == (state == 2)
        page = checked(await records(trace.c, 91, t["sheets"][0]["first_cursor"]))
        assert [r["raw_data"] for r in page["items"]] == [COPY]
    elif state == 5:
        assert t["sheets"][0]["matched_count"] == 0


async def test_account_and_missing_file(seeded):
    for cookie in ("", "__Host-pr_session=invalid", seeded.cookie(2)):
        for path in ("/files/17", PATH):
            checked(await seeded.c.get(path, headers=headers() | {"Cookie": cookie}), 401)
    checked(await seeded.c.get("/files/999", headers=headers()), 404)


async def test_signed_in_account_rechecked_for_both_entries(seeded):
    token = (await summary(seeded.c))["sheets"][0]["first_cursor"]
    async with seeded.db.begin() as db:
        await db.execute(text("UPDATE admin_users SET password_version=2 WHERE id=1"))
    checked(await seeded.c.get("/files/17", headers=headers()), 401)
    checked(await records(seeded.c, 91, token), 401)


async def test_safety_logs_and_no_writes(seeded, caplog, monkeypatch):
    c = seeded.c
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(logger, "propagate", True)
    caplog.set_level(logging.INFO, logger=logger.name)
    before = deepcopy(seeded.events)
    secret = "trace-sensitive-id-0054"
    r = await c.get("/files/17", headers=headers(secret))
    assert secret not in r.text and encode(secret) not in r.text
    checked(r)
    t = await summary(c)
    start = t["sheets"][0]["first_cursor"]
    checked(await records(c, 91, start, limit=1))
    failure = await records(c, 91, start, number=secret)
    checked(failure, 422)
    assert secret not in failure.text and encode(secret) not in failure.text

    def unavailable(conn, cursor, statement, params, context, many):
        if "raw_data_record" in statement.lower():
            raise SQLAlchemyError(secret + PRIVATE)

    event.listen(seeded.db.sync_engine, "before_cursor_execute", unavailable)
    try:
        error = await c.get("/files/17", headers=headers(secret))
    finally:
        event.remove(seeded.db.sync_engine, "before_cursor_execute", unavailable)
    assert checked(error, 503)["code"] == "ODS_UNAVAILABLE"
    assert secret not in error.text and PRIVATE not in error.text
    messages = [x for x in caplog.records if x.name == logger.name]
    assert len([x for x in messages if x.getMessage() == "http_request"]) >= 5
    log = " ".join(JsonFormatter().format(x) + str(vars(x)) for x in messages) + caplog.text
    for value in (secret, encode(secret), PID, encode(PID), PRIVATE):
        assert value not in log
    assert seeded.events == before and all(s.lstrip().startswith("select") for s, _ in seeded.sql)
