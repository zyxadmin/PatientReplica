from uuid import uuid4

import pytest
from pydantic import ValidationError

ACTIONS = {
    "literature_sources.update": ("literature_sources", "编辑数据源配置"),
    "literature_sources.test": ("literature_sources", "测试连接"),
    "literature_sources.enable": ("literature_sources", "启用数据源"),
    "literature_sources.disable": ("literature_sources", "停用数据源"),
    "literature_diseases.create": ("literature_diseases", "新增病种"),
    "literature_diseases.update": ("literature_diseases", "编辑病种"),
    "literature_diseases.enable": ("literature_diseases", "启用病种"),
    "literature_diseases.disable": ("literature_diseases", "停用病种"),
    "admin_users.update_memberships": ("admin_users", "调整账号归属"),
    "departments.create": ("departments", "创建部门"),
    "departments.update": ("departments", "编辑部门"),
    "departments.enable": ("departments", "启用部门"),
    "departments.disable": ("departments", "停用部门"),
    "departments.delete": ("departments", "删除部门"),
    "roles.create": ("roles", "创建角色"),
    "roles.update": ("roles", "编辑角色"),
    "roles.enable": ("roles", "启用角色"),
    "roles.disable": ("roles", "停用角色"),
    "roles.delete": ("roles", "删除角色"),
    "roles.update_permissions": ("roles", "更新角色权限"),
    "auth.login": ("auth", "登录"),
    "auth.logout": ("auth", "主动退出"),
    "admin_users.create": ("admin_users", "创建账号"),
    "admin_users.update": ("admin_users", "编辑账号"),
    "admin_users.enable": ("admin_users", "启用账号"),
    "admin_users.disable": ("admin_users", "停用账号"),
    "admin_users.grant_admin": ("admin_users", "授予管理员身份"),
    "admin_users.revoke_admin": ("admin_users", "撤销管理员身份"),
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
    assert len(DEFINITIONS) == 38
    changes = {
        "admin_users.update": {"changed_fields": ["phone"]},
        "admin_users.enable": {"status": 1},
        "admin_users.disable": {"status": 0},
        "admin_users.grant_admin": {"is_admin": True},
        "admin_users.revoke_admin": {"is_admin": False},
    }
    for action in ACTIONS:
        if action.startswith(("literature_diseases.", "literature_sources.")):
            assert DEFINITIONS[action].record_failure
            # Verify real successful events in the MySQL HTTP tests.
            with pytest.raises(ValidationError):
                Event.model_validate(
                    payload() | dict(action=action, details={"id": "1", "keywords": ["private"]})
                )
            continue
        if action == "admin_users.update_memberships":
            details = dict(
                id="11",
                added_departments=["1"],
                removed_departments=[],
                added_roles=["10"],
                removed_roles=[],
            )
            data = payload() | dict(action=action, details=details)
            assert Event.model_validate(data).model_dump(mode="json") == data
            failure = data | dict(success=False, details=None)
            assert Event.model_validate(failure).model_dump(mode="json") == failure
            with pytest.raises(ValidationError):
                Event.model_validate(data | dict(details=details | {"phone": "private"}))
            continue
        if action.startswith(("departments.", "roles.")):
            details = dict(
                id="11", name=None, status=None, changed_fields=None, added=None, removed=None
            )
            if action.endswith((".delete", ".create")):
                details["name"] = "示例"
            elif action.endswith(".update"):
                details["changed_fields"] = ["name"]
            elif action.endswith(".update_permissions"):
                details.update(added=["ods.view"], removed=[])
            else:
                details["status"] = int(action.endswith(".enable"))
            data = payload() | dict(action=action, details=details)
            assert Event.model_validate(data).model_dump(mode="json") == data
            failure = data | dict(success=False, details=None)
            assert Event.model_validate(failure).model_dump(mode="json") == failure
            with pytest.raises(ValidationError):
                Event.model_validate(data | dict(details=details | {"description": "private"}))
            continue
        assert DEFINITIONS[action].record_failure is (action not in {"auth.login", "auth.logout"})
        details = DETAILS if action == "admin_users.create" else None
        if action.startswith("medical_institutions."):
            details = INSTITUTION
        if action in changes:
            details = {
                "id": "11",
                "changed_fields": None,
                "status": None,
                "is_admin": None,
            } | changes[action]
            with pytest.raises(ValidationError):
                Event.model_validate(
                    payload() | dict(action=action, details=details | {"phone": "never-leak"})
                )
        data = payload() | dict(action=action, details=details)
        if action in changes or action == "admin_users.create":
            failure = data | dict(success=False, details=details if action in changes else None)
            assert Event.model_validate(failure).model_dump(mode="json") == failure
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
