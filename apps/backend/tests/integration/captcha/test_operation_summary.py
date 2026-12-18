"""Read back the aggregate and its list through the same authenticated API."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_sessions import USER_ID, check, login, update
from test_sessions import env as env
from test_sessions import keys as keys
from test_sessions import migrated as migrated
from test_sessions import migration_dir as migration_dir

from app.db.session import session_factory
from app.modules.operation_logs.events import DEFINITIONS, MODULES, Definition
from app.modules.operation_logs.publisher import Publisher
from app.modules.operation_logs.service import History

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
BASE = "/api/v1/operation-logs"
SUMMARY = BASE + "/summary"


async def add(env, rows):
    async with env.engine.begin() as db:
        await db.execute(
            text("""INSERT INTO operation_logs
            (id,event_id,operator_id,operator_name,action,success,request_id,created_at)
            VALUES (:id,:eid,:op,:name,:action,:success,:rid,:at)"""),
            [
                dict(
                    id=i,
                    eid=str(uuid4()),
                    op=int(op),
                    name=name,
                    action=action,
                    success=ok,
                    rid=uuid4().hex,
                    at=f"2026-01-01 00:00:{second:02d}",
                )
                for i, op, name, action, ok, second in rows
            ],
        )


async def fetch(c, path=SUMMARY, **params):
    start = datetime.now(UTC)
    response = await c.get(path, params=params)
    check(response, 200)
    data = response.json()["data"]
    if path == SUMMARY:
        assert start <= datetime.fromisoformat(data["updated_at"]) <= datetime.now(UTC)
        assert data["updated_at"].endswith("Z")
        assert data["total"] == data["success_count"] + data["failure_count"]
    return data


async def test_summary_scope_filters_snapshot_and_order(env, monkeypatch):
    c = env.c
    check(await c.get(SUMMARY), 401)
    await login(c)
    sent = []
    monkeypatch.setattr(Publisher, "submit", lambda self, event: sent.append(event))
    await update(env, "DELETE FROM operation_logs")
    empty = await fetch(c)
    assert empty["total"] == empty["success_count"] == empty["failure_count"] == 0
    assert empty["snapshot_id"] is None and empty["recent_operators"] == empty["top_modules"] == []
    await add(
        env,
        [
            (1, USER_ID, "旧姓名", "auth.login", 1, 1),
            (2, 2, "同名", "auth.logout", 1, 9),
            (3, 3, "同名", "auth.login", 0, 9),
            (4, 4, "四", "admin_users.change_own_password", 1, 6),
            (5, 5, "五", "auth.login", 1, 5),
            (6, 6, "六", "auth.logout", 0, 4),
            (7, USER_ID, "改名前", "auth.login", 1, 10),
            (8, USER_ID, "近姓名", "admin_users.change_own_password", 1, 10),
            (9, USER_ID, "延迟入库", "auth.logout", 0, 2),
        ],
    )
    first = await fetch(c, BASE, page_size=1)
    assert first["snapshot_id"] == "9" and first["total"] == 9
    # A new row with an old business timestamp must not change either ranking.
    await add(env, [(10, 6, "六", "auth.login", 1, 8)])
    summary = await fetch(c, snapshot_id=first["snapshot_id"])
    assert summary["snapshot_id"] == "9"
    assert (summary["total"], summary["success_count"], summary["failure_count"]) == (9, 6, 3)
    assert summary["top_modules"] == [
        {"module": "auth", "module_name": "身份认证", "count": 7},
        {"module": "admin_users", "module_name": "管理员管理", "count": 2},
    ]
    recent = summary["recent_operators"]
    assert [r["operator_id"] for r in recent] == [USER_ID, "3", "2", "4", "5"]
    assert recent[0] == dict(
        operator_id=USER_ID,
        operator_name="近姓名",
        last_operated_at="2026-01-01T00:00:10Z",
        count=4,
    )
    fresh = await fetch(c)
    assert fresh["total"] == 10 and fresh["snapshot_id"] == "10"
    assert fresh["recent_operators"][3]["operator_id"] == "6"
    assert (await fetch(c, BASE, snapshot_id=fresh["snapshot_id"]))["total"] == 10
    for params, total in [
        (dict(module="admin_users"), 2),
        (dict(action="auth.login"), 5),
        (dict(operator_id=USER_ID), 4),
        (dict(success=False), 3),
        (
            dict(
                created_at_start="2026-01-01T08:00:09+08:00", created_at_end="2026-01-01T00:00:10Z"
            ),
            2,
        ),
        (dict(success=False, action="auth.logout", module="auth", operator_id=USER_ID), 1),
    ]:
        stats = await fetch(c, **params)
        page = await fetch(c, BASE, **params)
        assert stats["total"] == page["total"] == total
        assert stats["snapshot_id"] == page["snapshot_id"]
        assert sum(m["count"] for m in stats["top_modules"]) == total
        assert {x["operator_id"] for x in stats["recent_operators"]} == {
            x["operator_id"] for x in page["items"]
        }
    assert stats["recent_operators"][0]["operator_name"] == "延迟入库"
    for invalid in [
        {"snapshot_id": "0"},
        {"page": 1},
        {"operator_id": "-1"},
        {"action": "invalid"},
        {"created_at_start": "2026-01-01"},
    ]:
        check(await c.get(SUMMARY, params=invalid), 422)
    from app.modules.operation_logs.schema import LogFilters

    restricted = History(session_factory(env.engine), visible_operator=3)
    scoped = await restricted.summary(LogFilters())
    assert scoped.total == scoped.failure_count == 1 and scoped.snapshot_id == "3"
    assert [x.operator_id for x in scoped.recent_operators] == ["3"]
    assert [x.count for x in scoped.top_modules] == [1]
    assert (await restricted.summary(LogFilters(operator_id=USER_ID))).total == 0
    await update(env, "UPDATE admin_users SET status=0")
    check(await c.get(SUMMARY), 401)
    assert not sent


async def test_module_limit_and_code_tiebreak(env, monkeypatch):
    await login(env.c)
    await update(env, "DELETE FROM operation_logs")
    rows = []
    for n in range(6):
        code = f"sample{n}"
        action = code + ".write"
        monkeypatch.setitem(MODULES, code, code)
        monkeypatch.setitem(DEFINITIONS, action, Definition(action, code, "测试"))
        rows.append((n + 1, 1, "甲", action, 1, 1))
    rows.append((7, 1, "甲", "sample5.write", 1, 2))
    await add(env, rows)
    result = await fetch(env.c)
    assert result["total"] == 7
    assert [m["module"] for m in result["top_modules"]] == [
        "sample5",
        "sample0",
        "sample1",
        "sample2",
        "sample3",
    ]
