"""Synthetic data for the read-only trace. No Alembic, broker or shared database."""

import asyncio
from base64 import urlsafe_b64encode
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest_asyncio
from sqlalchemy import event, insert, text
from test_ods_intake import ORIGIN, ROOT
from test_ods_intake import keys as keys

from app.db.base import Base
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.main import create_app
from app.modules.admin_users.model import AdminUser
from app.modules.auth.service import Authentication
from app.modules.medical_institutions.model import MedicalInstitution
from app.modules.ods.model import Batch, ImportErrorRow, ImportTask, RawFile, RawRecord, Sheet

NUMBER = "X-ODS-Patient-No"
FILE = "X-ODS-File-Id"
PID = "00Ab-患者%_"
PRIVATE = "private-marker-病历"
LABEL = "脱敏患者编号"
MID = [["基础", None, "结果", "结果"], ["来源", LABEL, "值", "值"]]
COPY = ["A", PID, None, PRIVATE]
TABLES = (
    AdminUser,
    MedicalInstitution,
    Batch,
    RawFile,
    ImportTask,
    Sheet,
    RawRecord,
    ImportErrorRow,
)


def encode(number):
    return urlsafe_b64encode(number.encode()).decode().rstrip("=")


def headers(number=PID, fid=None):
    result = {NUMBER: encode(number)}
    if fid is not None:
        result[FILE] = str(fid)
    return result


def checked(response, status=200):
    # Do not include a successful medical response in a failure report.
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["request_id"] and body["request_id"] == response.headers["x-request-id"]
    if status >= 400:
        assert body["data"] is None and body["code"] != "SUCCESS"
        return body
    assert body["code"] == "SUCCESS"
    return body["data"]


async def summary(client, fid=17, number=PID):
    data = checked(await client.get(f"/files/{fid}", headers=headers(number)))
    assert data["id"] == str(fid)
    assert data.get("patient_trace") is not None, "missing patient_trace"
    return data["patient_trace"]


async def records(client, sid, cursor, *, number=PID, fid=17, **params):
    return await client.get(
        f"/sheets/{sid}/records", headers=headers(number, fid), params={"cursor": cursor, **params}
    )


async def seed_file(db, fid, bid, org, *, status=2, count=0, sheets=0, void=False, digest=None):
    done = int(status in (2, 3, 5))
    await db.execute(
        insert(RawFile).values(
            id=fid,
            batch_id=bid,
            institution_id=org,
            file_name=f"mock-{fid}.xlsx",
            file_type="XLSX",
            file_path=f"{fid}.xlsx",
            file_size=100,
            file_hash=digest or f"{fid:064x}",
            uploaded_by=1,
            status=status,
            sheet_count=sheets,
            scan_complete=done,
            success_rows=count,
            total_rows=count,
            voided_at=datetime(2026, 1, 2) if void else None,
            voided_by=1 if void else None,
            void_reason="模拟作废" if void else None,
        )
    )
    await db.execute(
        insert(ImportTask).values(
            id=fid,
            file_id=fid,
            celery_task_id=f"trace-{fid}",
            status=status,
            success_rows=count,
            total_rows=count,
            scan_complete=done,
            finished_at=datetime(2026, 1, 1) if status >= 2 else None,
        )
    )


async def seed_sheet(
    db, fid, bid, sid, no, name, domain, head, rows, *, status=2, kind="BUSINESS", merges=()
):
    await db.execute(
        insert(Sheet).values(
            id=sid,
            file_id=fid,
            sheet_no=no,
            sheet_name=name,
            sheet_type=kind,
            data_domain=domain,
            headers=head,
            header_row=1,
            header_end_row=len(head),
            header_merges=list(merges),
            data_start_row=len(head) + 1,
            scan_complete=int(status in (2, 3, 5)),
            status=status,
            success_rows=len(rows),
            total_rows=len(rows),
        )
    )
    if rows:
        await db.execute(
            insert(RawRecord),
            [
                dict(file_id=fid, batch_id=bid, task_id=fid, sheet_id=sid, row_no=n, raw_data=row)
                for n, row in rows
            ],
        )


@pytest_asyncio.fixture
async def trace(mysql, keys, tmp_path):
    cfg = mysql.settings.model_copy(update={"ods_storage_root": tmp_path})
    assert cfg.app_env == "test" and cfg.mysql_host == "127.0.0.1"
    assert cfg.mysql_database == cfg.mysql_user and cfg.mysql_database.startswith("test_")
    engine = create_engine(cfg)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text("SELECT DATABASE()")) == cfg.mysql_database
            assert (await db.scalar(text("SELECT VERSION()"))).startswith("8.4.")
            tables = [m.__table__ for m in TABLES]
            if not getattr(mysql, "trace_ready", False):
                assert not (await db.execute(text("SHOW TABLES"))).all()
                await db.run_sync(Base.metadata.create_all, tables=tables)
                mysql.trace_ready = True
            for table in reversed(tables):
                await db.execute(table.delete())
            await db.execute(
                insert(AdminUser),
                [
                    dict(
                        id=i,
                        username=f"mock{i}",
                        real_name="虚构",
                        phone=f"1390000000{i}",
                        password_hash="unused",
                        status=int(i == 1),
                        is_admin=True,
                    )
                    for i in (1, 2)
                ],
            )
            await db.execute(
                insert(MedicalInstitution),
                [
                    dict(
                        id=i,
                        institution_code=f"MI{i:06}",
                        institution_name=f"虚构{i}",
                        institution_type=1,
                    )
                    for i in (1, 2)
                ],
            )
            await db.execute(
                insert(Batch),
                [
                    dict(
                        id=i,
                        institution_id=org,
                        batch_no=f"trace{i}",
                        created_by=1,
                        key_hash=f"{i:064x}",
                        request_hash=f"{i:064x}",
                        receipt={},
                        file_count=1,
                        status=2,
                    )
                    for i, org in [(15, 1), (16, 1), (18, 2)]
                ],
            )
        app = create_app(cfg)
        app.state.settings = cfg
        app.state.sessions = session_factory(engine)
        app.state.auth = Authentication(
            cfg, keys, app.state.sessions, None, "", asyncio.Semaphore(1)
        )
        events = []
        app.state.operation_publisher = SimpleNamespace(submit=events.append)

        def cookie(uid):
            return f"__Host-pr_session={keys.issue(uid, 1)[0]}"

        statements = []

        @event.listens_for(engine.sync_engine, "after_cursor_execute")
        def capture(conn, cursor, statement, parameters, context, many):
            statements.append((statement.lower(), cursor.rowcount))

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN + ROOT + "/",
            headers={"Cookie": cookie(1)},
        ) as client:
            yield SimpleNamespace(
                c=client,
                db=engine,
                sessions=app.state.sessions,
                cookie=cookie,
                sql=statements,
                events=events,
            )
        assert not events
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def seeded(trace):
    # IDs deliberately disagree with sheet order. A second domain can have zero matches.
    rows = [(900, COPY), (4, COPY), (25, ["B", PID, "", PRIVATE]), (3, [PID, "other", "", PID])]
    for i, value in enumerate(
        [
            None,
            "",
            "   ",
            PID.lower(),
            PID[2:],
            PID + " ",
            " " + PID,
            PID + "x",
            "00Ab-患者xx",
            "null",
            "0007",
            "7",
            'Q"\\字',
        ],
        50,
    ):
        rows.append((i, [PID, value, "0", None]))
    async with trace.db.begin() as db:
        await seed_file(db, 17, 15, 1, count=len(rows) + 2, sheets=4)
        await seed_sheet(db, 17, 15, 91, 2, "中列", "共享域", MID, rows, merges=["A1:B1"])
        await seed_sheet(
            db,
            17,
            15,
            51,
            1,
            "字段字典",
            None,
            [["来源", LABEL]],
            [(2, ["A", PID])],
            kind="DICTIONARY",
        )
        await seed_sheet(
            db, 17, 15, 35, 3, "末列", "共享域", [["组", "组"], ["结果", LABEL]], [(8, ["K", PID])]
        )
        await seed_sheet(
            db, 17, 15, 22, 4, "首列", "独立域", [["组", "组"], [LABEL, "结果"]], [(6, ["B", PID])]
        )
        for fid, bid, org in [(18, 15, 1), (19, 16, 1), (20, 18, 2)]:
            await seed_file(db, fid, bid, org, count=1, sheets=1)
            await seed_sheet(
                db,
                fid,
                bid,
                100 + fid,
                1,
                "中列",
                "共享域",
                MID,
                [(4, ["other", PID, str(fid), None])],
            )
    trace.sql.clear()
    return trace
