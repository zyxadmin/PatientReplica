"""Recovery exhaustion describes the cause. Only file advice selects the next action."""

import os

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_interruption import admit, child, existing, queued, scan
from ods_retry import initial
from ods_retry_jobs import seed
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_intake import result
from test_ods_recovery import change, rows
from test_ods_recovery import private_broker as private_broker
from test_ods_retry_edges import expire_round

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


CODE = "EXECUTION_EXHAUSTED"
OLD = "执行中断，已达自动接续上限，请核对后重新扫描"
MESSAGE = "导入中断，自动恢复次数已达上限，请查看文件处理建议"


async def exhausted_rescan(api, stack):
    entry = await admit(api)
    # Simulate expired claims, with the actual recovery CLI deciding each successor.
    for n in range(4):
        tid = entry["task_id"]
        queued(stack, tid).ack()
        await change(api, "UPDATE raw_file SET status=1 WHERE status=0")
        await change(
            api,
            """UPDATE raw_import_task SET status=1,started_at=UTC_TIMESTAMP(6)
            -INTERVAL 181 SECOND,lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND,
            next_dispatch_at=NULL WHERE id=:tid AND status=0""",
            tid=int(tid),
        )
        await scan(stack)
        if n < 3:
            entry = await child(api, stack, entry)
    return entry


@pytest.mark.parametrize("action", ["RETRY_FAILED_ROWS", "RESCAN"])
async def test_exhaustion_message(api, transport, action):
    if action == "RETRY_FAILED_ROWS":
        first = await initial(api, transport)
        current, _ = await seed(api, first, 1)
        entry = await expire_round(api, transport, current, await existing(api, first), {})
    else:
        entry = await exhausted_rescan(api, transport)
    assert transport.queue.qsize() == 0
    fid = entry["file_id"]
    ((eid, stored),) = await rows(
        api,
        """SELECT id,error_message FROM raw_import_error
        WHERE error_code=:code AND task_id=:tid AND status=0""",
        code=CODE,
        tid=int(entry["task_id"]),
    )

    async def public():
        info = result(await api.get("/files/" + fid))
        assert info["recommended_action"] == action
        (item,) = result(await api.get("/import-errors", file_id=fid, error_code=CODE))["items"]
        detail = result(await api.get(f"/import-errors/{eid}"))
        assert item["id"] == str(eid) and item["error_code"] == CODE and not item["retryable"]
        assert all(detail[k] == v for k, v in item.items())
        return item["error_message"]

    fresh = await public()
    assert api.db.url.host == "127.0.0.1" and api.db.url.database.startswith("test_")
    if stored != OLD:
        await change(
            api, "UPDATE raw_import_error SET error_message=:old WHERE id=:eid", old=OLD, eid=eid
        )
    history = await public()
    assert await rows(api, "SELECT error_message FROM raw_import_error WHERE id=:eid", eid=eid) == [
        (OLD,)
    ]
    print(action, "stored / list+detail / historical list+detail", stored, fresh, history)
    assert (stored, fresh, history) == (MESSAGE, MESSAGE, MESSAGE)
