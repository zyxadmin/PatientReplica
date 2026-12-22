"""Explicit frozen sample run: pytest --mysql tests/integration/ods/ods_trace_sample.py.

ODS_TRACE_SAMPLE must point to the approved fictitious workbook. It is not distributed
in the source repository. The oracle uses openpyxl, never the ODS reader or HTTP.
"""

import hashlib
import os
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from time import monotonic
from zipfile import ZipFile

import pytest
import pytest_asyncio
from ods_trace import checked, records, seed_file, summary
from ods_trace import trace as trace
from openpyxl import load_workbook
from sqlalchemy import select
from test_ods_intake import keys as keys

from app.modules.ods import import_repository, import_service
from app.modules.ods.execution import Progress
from app.modules.ods.model import RawFile, RawRecord, Sheet
from app.modules.ods.workbook import Workbook

DIGEST = "6bbd5fe1d5c2f2caa2bc5599a163484a94a7f90f112590c1005373f9709e8df5"
SHEETS = [
    ("门诊记录", "门诊诊疗", 1000),
    ("检验明细", "检验结果", 3000),
    ("检查报告", "辅助检查", 400),
    ("随访记录", "门诊随访", 600),
]
TARGETS = {
    "SIM-P00119": ([[13, 191], [32, 33, 34, 571, 572], [7], [7, 103]], 10, 106),
    "SIM-P00001": (
        [
            [414, 526, 740],
            [1244, 1245, 1246, 1571, 1572, 1573, 2209, 2210, 2211],
            [160, 293],
            [253, 312, 432],
        ],
        17,
        178,
    ),
}
pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]


def display(cell):
    v = cell.value
    if v is None:
        return None
    if cell.is_date:
        assert cell.number_format == "yyyy-mm-dd hh:mm"
        return (v + timedelta(seconds=30)).strftime("%Y-%m-%d %H:%M")
    if cell.number_format == "0.0":
        return f"{v:.1f}"
    assert cell.number_format in ("0", "General")
    return str(v)


@pytest.fixture(scope="module")
def sample():
    raw = Path(os.environ["ODS_TRACE_SAMPLE"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DIGEST
    book = load_workbook(BytesIO(raw))
    assert book.sheetnames == ["字段字典", *(s[0] for s in SHEETS)]
    dictionary = list(book.worksheets[0].values)[1:]
    assert len(dictionary) == 42
    expected = []
    for tab, (name, domain, count) in zip(book.worksheets[1:], SHEETS, strict=True):
        assert tab.max_row == count + 2
        head = [list(row) for row in tab.values][:2]
        assert [(int(r[8]), r[3], r[1]) for r in dictionary if r[7] == name] == [
            (i, v, domain) for i, v in enumerate(head[1], 1)
        ]
        data = {i: [display(c) for c in row] for i, row in enumerate(tab.iter_rows(min_row=3), 3)}
        for pid, (wanted, _, _) in TARGETS.items():
            col = head[1].index("脱敏患者编号")
            assert [n for n, r in data.items() if r[col] == pid] == wanted[len(expected)]
        expected.append((head, sorted(map(str, tab.merged_cells.ranges)), data))
    book.close()
    return raw, expected


@pytest_asyncio.fixture
async def imported(trace, sample):
    raw, expected = sample
    async with trace.db.begin() as db:
        await seed_file(db, 17, 15, 1, status=0, digest=DIGEST)
        await db.execute(
            RawFile.__table__.update().where(RawFile.id == 17).values(file_size=len(raw))
        )
    async with trace.sessions.begin() as db:
        assert await import_repository.claim(db, 17, timedelta(minutes=3))
    job = import_repository.Execution(15, 17, 17, 0)
    with ZipFile(BytesIO(raw)) as archive:
        book = Workbook(archive, 2**30, 64 * 1024 * 1024)
        assert await import_service.parse(trace.sessions, job, book, 500, Progress())
    await import_service.finish(trace.sessions, job, True, None)
    async with trace.sessions() as db:
        file = await db.get(RawFile, 17)
        assert file.status == 2 and file.success_rows == 5000 and file.scan_complete
        sheets = list(
            await db.scalars(select(Sheet).where(Sheet.file_id == 17).order_by(Sheet.sheet_no))
        )
        assert [s.success_rows for s in sheets] == [42, 1000, 3000, 400, 600]
        for s, (head, merges, rows) in zip(sheets[1:], expected, strict=True):
            assert s.headers == head and sorted(s.header_merges) == merges
            persisted = await db.execute(
                select(RawRecord.row_no, RawRecord.raw_data).where(
                    RawRecord.file_id == 17, RawRecord.sheet_id == s.id
                )
            )
            assert dict(persisted.all()) == rows
    trace.sql.clear()
    return trace, [str(s.id) for s in sheets[1:]], expected


async def test_real_import_and_ordinary_read(imported):
    api, ids, expected = imported
    detail = checked(await api.c.get("/files/17"))
    assert detail["batch_id"] == "15" and detail["file_hash"] == DIGEST
    for sid, (_, _, rows) in zip(ids, expected, strict=True):
        page = checked(await api.c.get(f"/sheets/{sid}/records", params={"limit": 1}))
        assert page["items"][0]["raw_data"] == rows[3]


@pytest.mark.parametrize("target", list(TARGETS), ids=["ten", "seventeen"])
async def test_trace_sample(imported, target):
    api, ids, expected = imported
    pid = target
    positions, total, width = TARGETS[pid]
    await verify_patient(api, ids, expected, pid, positions, total, width)


async def verify_patient(api, ids, expected, pid, positions, total, width):
    now = monotonic()
    t = await summary(api.c, number=pid)
    print("summary ms", round((monotonic() - now) * 1000, 2))
    reads = [n for s, n in api.sql if "raw_data_record" in s]
    assert reads and 0 <= sum(reads) < 50
    assert t["matched_total"] == total and t["complete"] and not t["warnings"]
    assert [(d["data_domain"], d["matched_count"], d["complete"]) for d in t["domains"]] == [
        (s[1], len(ns), True) for s, ns in zip(SHEETS, positions, strict=True)
    ]
    cells = 0
    for i, (entry, sid, (head, merges, rows), wanted) in enumerate(
        zip(t["sheets"], ids, expected, positions, strict=True)
    ):
        name, domain, _ = SHEETS[i]
        assert entry["sheet_id"] == sid and entry["sheet_no"] == i + 2 and entry["queryable"]
        assert entry["sheet_name"] == name and entry["data_domain"] == domain
        assert entry["matched_count"] == len(wanted)
        token = entry["first_cursor"]
        for offset in range(0, len(wanted), 2):
            assert token
            api.sql.clear()
            page = checked(await records(api.c, sid, token, number=pid, limit=2))
            reads = [n for s, n in api.sql if "raw_data_record" in s]
            assert reads and 0 <= sum(reads) < 50
            assert page["sheet_id"] == sid and page["data_domain"] == domain
            assert page["headers"] == head and sorted(page["header_merges"]) == merges
            assert [(c["column_no"], c["field_name"]) for c in page["columns"]] == list(
                enumerate(head[1], 1)
            )
            assert [row["row_no"] for row in page["items"]] == wanted[offset : offset + 2]
            for row in page["items"]:
                assert row["raw_data"] == rows[row["row_no"]]
                cells += len(row["raw_data"])
            token = page["next_cursor"]
        assert token is None
    assert cells == width
