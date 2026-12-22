from uuid import uuid4

import pytest
from pydantic import ValidationError

ACTIONS = {
    "auth.login": ("auth", "登录"),
    "auth.logout": ("auth", "主动退出"),
    "admin_users.create": ("admin_users", "创建管理员"),
    "admin_users.change_own_password": ("admin_users", "修改本人密码"),
    "medical_institutions.create": ("medical_institutions", "新增医疗机构"),
    "medical_institutions.update": ("medical_institutions", "编辑医疗机构"),
    "medical_institutions.enable": ("medical_institutions", "启用医疗机构"),
    "medical_institutions.disable": ("medical_institutions", "停用医疗机构"),
    "ods.create_import_batch": ("ods", "创建导入批次"),
    "ods.rescan_file": ("ods", "重新扫描原件"),
    "ods.retry_failed_rows": ("ods", "重试失败行"),
    "ods.void_file": ("ods", "作废文件"),
    "ods.void_import_batch": ("ods", "作废导入批次"),
}
INSTITUTION = {
    "id": "18446744073709551615",
    "institution_code": "MI000001",
    "institution_name": "示例医院",
}
DETAILS = {"id": "9007199254740999", "username": "new_test", "real_name": "示例"}


def payload():
    return dict(
        event_id=str(uuid4()),
        action="admin_users.create",
        success=True,
        details=DETAILS,
        operator_id=5,
        operator_name="创建人",
        ip_address="2001:db8::1",
        request_id=uuid4().hex,
        created_at="2026-12-17T16:00:00.123456Z",
    )


def test_wire_contract():
    from app.modules.operation_logs.events import DEFINITIONS, Event

    assert {d.action: (d.module, d.name) for d in DEFINITIONS.values()} == ACTIONS
    assert len(DEFINITIONS) == 13
    for action in ACTIONS:
        assert DEFINITIONS[action].record_failure is False
        details = DETAILS if action == "admin_users.create" else None
        if action.startswith("medical_institutions."):
            details = INSTITUTION
        data = payload() | dict(action=action, details=details)
        assert Event.model_validate(data).model_dump(mode="json") == data


def test_only_safe_events():
    from app.modules.operation_logs.events import Event

    for bad in [
        {"action": "admin_users.read"},
        {"action": "auth.login"},
        {"details": None},
        {"success": False},
        {"ip_address": "not an IP"},
        {"created_at": "2026-12-17T16:00:00"},
        {"cookie": "never-leak"},
        {"details": DETAILS | {"initial_password": "never-leak"}},
        {"details": DETAILS | {"failure_reason": "never-leak"}},
        {"request_id": ""},
    ]:
        with pytest.raises(ValidationError) as caught:
            Event.model_validate(payload() | bad)
        assert "never-leak" not in str(caught.value)


def test_institution_snapshot_only():
    from app.modules.operation_logs.events import Event

    base = payload() | {"action": "medical_institutions.create", "details": INSTITUTION}
    for bad in [
        {"action": "admin_users.create"},
        {"action": "medical_institutions.list"},
        {"details": DETAILS},
        {"details": None},
        {"success": False},
        {"details": INSTITUTION | {"id": "18446744073709551616"}},
        {"details": INSTITUTION | {"institution_code": "MI123"}},
        *(
            {"details": INSTITUTION | {k: "never-leak"}}
            for k in ("contact_phone", "contact_name", "remark", "province")
        ),
    ]:
        with pytest.raises(ValidationError) as caught:
            Event.model_validate(base | bad)
        assert "never-leak" not in str(caught.value)
