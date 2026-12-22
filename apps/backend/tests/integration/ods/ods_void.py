"""5A: observations through real signed requests, independent SQL and original bytes."""

from datetime import UTC, datetime

from ods_broker import worker
from ods_interruption import snapshot
from ods_retry import done
from ods_workbooks import workbook
from test_ods_intake import BATCH, ROOT, result
from test_ods_recovery import rows

FILE = "/files"
REASON = "private-marker-作废"
ACTIONS = {FILE: "ods.void_file", BATCH: "ods.void_import_batch"}


async def void(api, kind, key, *, reason=REASON, uid=2, headers=None, body=None):
    return await api.c.post(
        f"{ROOT}{kind}/{key}/void",
        headers=api.auth[uid] if headers is None else headers,
        json={"void_reason": reason} if body is None else body,
    )


def recorded(api, response, kind, uid=2):
    (item,) = [e for e in api.events if e.request_id == response.headers["x-request-id"]]
    assert item.action == ACTIONS[kind] and item.success and item.operator_id == uid
    assert item.details is None and "private-marker" not in str(item)


async def submitted(api, count=2):
    files = [(f"private-marker-{i}.xlsx", workbook(extra=i)) for i in range(count)]
    receipt = result(await api.upload(*files), 202)
    assert receipt["accepted_count"] == count
    return files, receipt


async def complete(api, stack, count=2):
    files, receipt = await submitted(api, count)
    with worker(stack):
        for i, entry in enumerate(receipt["files"]):
            task = await done(api, stack, entry)
            assert (task["status"], task["success_rows"], task["failed_rows"]) == (2, 4 + i, 0)
    assert stack.queue.qsize() == 0
    return files, receipt


def originals(api):
    return {p.relative_to(api.root): p.read_bytes() for p in api.root.rglob("*") if p.is_file()}


async def unchanged(api, stack):
    return (await snapshot(api), originals(api), list(api.events), stack.queue.qsize())


async def history(api):
    # All columns, including task ownership, physical row IDs, cell metadata and dictionary.
    state = await snapshot(api)
    batches = await rows(
        api, "SELECT id,key_hash,request_hash,receipt FROM raw_import_batch ORDER BY id"
    )
    files = await rows(
        api,
        """SELECT id,batch_id,file_hash,file_path,status,scan_complete,
                     total_rows,success_rows,failed_rows FROM raw_file ORDER BY id""",
    )
    return (batches, files, state[2:], originals(api))


async def marks(api):
    return await rows(
        api,
        """SELECT id,voided_at,voided_by,void_reason,active_hash,file_hash
                      FROM raw_file ORDER BY id""",
    )


async def check_file(api, fid, *, reason=REASON, uid=2):
    info = result(await api.get(f"/files/{fid}"))
    assert info["id"] == fid and info["voided_by"] == str(uid)
    assert info["void_reason"] == reason
    assert (info["recommended_action"], info["action_block_reason"]) == (None, "VOIDED")
    (row,) = [r for r in await marks(api) if r.id == int(fid)]
    assert row.active_hash is None and row.void_reason == reason and row.voided_by == uid
    assert datetime.fromisoformat(info["voided_at"]) == row.voided_at.replace(tzinfo=UTC)
    return info


async def aggregate(api, bid, *, count, status, ok, failed=0):
    item = result(await api.get(f"{BATCH}/{bid}"))
    assert (
        item["file_count"],
        item["status"],
        item["total_rows"],
        item["success_rows"],
        item["failed_rows"],
    ) == (count, status, ok + failed, ok, failed)
    matching = result(await api.get(BATCH, status=status))
    assert matching["total"] == 1 and matching["items"][0]["id"] == bid
    other = result(await api.get(BATCH, status=2 if status != 2 else 6))
    assert other["total"] == 0
    summary = result(await api.get("/summary"))
    ((warnings,),) = await rows(
        api,
        """SELECT COUNT(*) FROM raw_import_error e
                   JOIN raw_file f ON f.id=e.file_id WHERE f.voided_at IS NULL
                   AND e.severity=2 AND e.status=0""",
    )
    assert {k: v for k, v in summary.items() if k != "updated_at"} == dict(
        batch_count=int(bool(count)),
        institution_count=int(bool(count)),
        file_count=count,
        business_sheet_count=count,
        total_rows=ok + failed,
        success_rows=ok,
        failed_rows=failed,
        waiting_task_count=0,
        running_task_count=0,
        warning_count=warnings,
    )
    return item
