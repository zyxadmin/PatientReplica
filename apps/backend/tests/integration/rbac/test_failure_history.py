"""Exercise the task locally and query real HTTP routes in separate empty MySQL schemas."""

import asyncio
import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import text

from app.core.config import DatabaseSettings
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import LOGS, rows
from tests.integration.rbac.test_rbac_migration import pytestmark as marks
from tests.unit.test_failure_audit import CONFLICT, CREATE, INTERNAL, failure
from tests.unit.test_operation_events import DETAILS, INSTITUTION, payload

pytestmark = [*marks, pytest.mark.asyncio]

# Run the registered task synchronously in a fresh process. No broker connection or
# cached Celery configuration. Credentials come only from the verified isolated fixture.
TASK = """
import json, sys
from celery.exceptions import Reject
from app.modules.operation_logs.consumer import persist
for reject, message in json.load(sys.stdin):
    try:
        persist.run(message)
    except Reject as exc:
        if not reject or exc.requeue:
            raise
    else:
        assert not reject, "Invalid message accepted"
"""


async def consume(*cases):
    allowed = {name.upper() for name in DatabaseSettings.model_fields}
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "APP_ENV"}
        or k.upper() in allowed
    }
    env.update(PR_BROKER_HOST="127.0.0.1", PR_BROKER_PASSWORD="unused")
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-B", "-c", TASK],
        input=json.dumps(cases),
        text=True,
        env=env,
        check=True,
        timeout=40,
    )


async def test_consumer_replay_and_invalid_payload(api):
    message = failure(CREATE, CONFLICT)
    forged = failure(CREATE, CONFLICT | {"error_message": "never-leak"})
    second = failure("ods.rescan_file", INTERNAL) | {"request_id": message["request_id"]}
    await consume((True, forged), (False, message), (False, message), (False, second))
    saved = await rows(api, "SELECT * FROM operation_logs WHERE id > 1 ORDER BY id")
    assert len(saved) == 2
    for row, expected in zip(saved, (message, second), strict=True):
        assert row["success"] == 0
        for key in ("event_id", "action", "request_id", "operator_id", "operator_name"):
            assert row[key] == expected[key]
        assert json.loads(row["details"]) == expected["details"]
        detail = body(await api.client.get(f"{LOGS}/{row['id']}", headers=api.admin))
        assert detail["success"] is False and detail["details"] == expected["details"]


async def test_old_messages_and_snapshots(api):
    account = {"id": "11", "status": 0, "is_admin": None, "changed_fields": None}
    directory = dict(
        id="11", name="示例", status=None, changed_fields=None, added=None, removed=None
    )
    membership = dict(
        id="11",
        added_departments=["1"],
        removed_departments=[],
        added_roles=["10"],
        removed_roles=[],
    )
    cases = [
        (failure("admin_users.create", None), None),
        (failure("roles.update_permissions", None), None),
        (failure("admin_users.disable", account), "account"),
        (payload(), "details"),
        (payload() | dict(action=CREATE, details=INSTITUTION), "institution"),
        (payload() | dict(action="departments.create", details=directory), "directory"),
        (
            payload() | dict(action="admin_users.update_memberships", details=membership),
            "membership",
        ),
    ]
    await consume(*[(False, event) for event, _ in cases])
    records = await rows(api, "SELECT id,event_id FROM operation_logs WHERE id > 1 ORDER BY id")
    for record, (message, key) in zip(records, cases, strict=True):
        assert record["event_id"] == message["event_id"]
        result = body(await api.client.get(f"{LOGS}/{record['id']}", headers=api.admin))
        assert result["action"] == message["action"] and result["success"] is message["success"]
        assert result["details"] == (DETAILS if key == "details" else None)
        if key:
            assert result[key] == message["details"]
    assert not api.logs


@pytest.mark.parametrize(
    "action,reason",
    [
        (CREATE, CONFLICT),
        ("admin_users.create", INTERNAL),
        ("ods.retry_failed_rows", INTERNAL),
    ],
)
async def test_stored_reason_permissions_and_summary(api, action, reason):
    # Independent of Event and the writer so an incompatible reader cannot hide behind a producer.
    async with api.db.begin() as db:
        await db.execute(
            text("""
            INSERT INTO operation_logs
            (id,event_id,operator_id,operator_name,action,success,details,request_id,created_at)
            VALUES (2,UUID(),11,'Original',:action,0,:details,REPEAT('b',32),NOW(6))
        """),
            {"action": action, "details": json.dumps(reason)},
        )
    path = LOGS + "/2"
    for url in (path, LOGS, LOGS + "/summary"):
        body(await api.client.get(url), 401, "AUTH_UNAUTHORIZED")
        denied = await api.client.get(url, headers=api.user)
        body(denied, 403, "AUTH_FORBIDDEN")
        assert reason["error_code"] not in denied.text
    summary = body(await api.client.get(LOGS + "/summary", headers=api.admin))
    assert (summary["total"], summary["success_count"], summary["failure_count"]) == (2, 1, 1)
    query = {"action": action, "success": "false", "snapshot_id": summary["snapshot_id"]}
    filtered = body(await api.client.get(LOGS + "/summary", headers=api.admin, params=query))
    assert filtered["failure_count"] == filtered["total"] == 1
    page = body(await api.client.get(LOGS, headers=api.admin, params=query))
    assert page["total"] == len(page["items"]) == 1
    item = page["items"][0]
    assert item["id"] == "2" and item["action"] == action and item["success"] is False
    assert {"details", "error_code", "error_message"}.isdisjoint(item)
    result = body(await api.client.get(path, headers=api.admin))
    assert result["request_id"] == "b" * 32 and result["operator_name"] == "Original"
    assert result["success"] is False and result["action"] == action
    assert result["details"] == reason
    assert all(
        result.get(key) is None for key in ("account", "directory", "membership", "institution")
    )
    assert not api.logs
