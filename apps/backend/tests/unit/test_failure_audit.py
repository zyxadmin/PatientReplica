"""Failure audit contract. Inputs are independent of the production error catalog."""

import json

import pytest
from pydantic import ValidationError

from app.main import create_app
from app.modules.operation_logs.events import DEFINITIONS, Event
from scripts.export_openapi import render
from tests.unit.test_operation_events import ACTIONS, INSTITUTION, payload

AUTH = {"auth.login", "auth.logout"}
INTERNAL = {"error_code": "COMMON_INTERNAL_ERROR", "error_message": "服务内部错误"}
CREATE = "medical_institutions.create"
CONFLICT = {"error_code": "INSTITUTION_NAME_CONFLICT", "error_message": "医疗机构名称已存在"}


def failure(action, details):
    return payload() | dict(action=action, success=False, details=details)


def test_failure_catalog():
    assert {a for a, d in DEFINITIONS.items() if d.record_failure} == ACTIONS.keys() - AUTH
    assert len(ACTIONS) == 30


@pytest.mark.parametrize("action", sorted(ACTIONS.keys() - AUTH))
def test_internal_failure_round_trip(action):
    message = failure(action, INTERNAL)
    event = Event.model_validate(message)
    assert json.loads(event.model_dump_json()) == message
    assert Event.model_validate_json(event.model_dump_json()) == event


@pytest.mark.parametrize(
    ("action", "reason"),
    [
        (CREATE, CONFLICT),
        (
            "admin_users.change_own_password",
            dict(error_code="CURRENT_PASSWORD_INVALID", error_message="当前密码错误"),
        ),
        (
            "ods.create_import_batch",
            dict(error_code="ODS_FILE_DUPLICATE", error_message="文件均已存在"),
        ),
        ("roles.update_permissions", dict(error_code="AUTH_FORBIDDEN", error_message="无权访问")),
    ],
)
def test_specific_failure_round_trip(action, reason):
    message = failure(action, reason)
    assert Event.model_validate(message).model_dump(mode="json") == message


def test_reject_wrong_outcome_or_action():
    for action in [*sorted(AUTH), "admin_users.read", "ods.list"]:
        with pytest.raises(ValidationError):
            Event.model_validate(failure(action, INTERNAL))
    for action in ACTIONS:
        with pytest.raises(ValidationError):
            Event.model_validate(failure(action, INTERNAL) | {"success": True})
    for action in (
        "admin_users.update",
        "roles.create",
        "ods.void_file",
        "medical_institutions.enable",
    ):
        with pytest.raises(ValidationError):
            Event.model_validate(failure(action, CONFLICT))
    for action in ACTIONS:
        if action.startswith(("medical_institutions.", "ods.")) or action.endswith(
            "change_own_password"
        ):
            with pytest.raises(ValidationError):
                Event.model_validate(failure(action, None))


def test_no_raw_or_mismatched_reasons():
    forbidden = {"error_code": "AUTH_FORBIDDEN", "error_message": "无权访问"}
    for key, value in (("id", "11"), ("target_id", "11"), ("name", "never-leak")):
        with pytest.raises(ValidationError):
            Event.model_validate(failure("roles.update_permissions", forbidden | {key: value}))
    for bad in (
        {},
        {"error_message": CONFLICT["error_message"]},
        {"error_code": CONFLICT["error_code"]},
        CONFLICT | {"error_message": INTERNAL["error_message"]},
        CONFLICT | {"error_code": "UNKNOWN_ERROR"},
        CONFLICT | {"error_message": "never-leak"},
        CONFLICT | {"error_code": "never-leak"},
        CONFLICT | INSTITUTION,
        *[CONFLICT | {k: "never-leak"} for k in ("sql", "phone", "password", "patient_id")],
    ):
        with pytest.raises(ValidationError) as caught:
            Event.model_validate(failure(CREATE, bad))
        assert "never-leak" not in str(caught.value)
    for action, key in (
        ("ods.create_import_batch", "filename"),
        ("admin_users.change_own_password", "current_password"),
        ("roles.create", "description"),
        ("admin_users.update", "email"),
    ):
        with pytest.raises(ValidationError):
            Event.model_validate(failure(action, INTERNAL | {key: "never-leak"}))


def test_detail_contract_reachable_from_exported_operation():
    doc = json.loads(render(create_app().openapi()))
    schemas = doc["components"]["schemas"]

    def resolve(schema):
        return schemas[schema["$ref"].split("/")[-1]] if "$ref" in schema else schema

    operations = [
        op["operationId"]
        for path in doc["paths"].values()
        for op in path.values()
        if isinstance(op, dict) and "operationId" in op
    ]
    assert len(set(operations)) == len(operations) == 58
    root = doc["paths"]["/api/v1/operation-logs/{id}"]["get"]
    response = root["responses"]["200"]["content"]["application/json"]["schema"]
    detail = resolve(resolve(response)["properties"]["data"])
    assert {"account", "membership", "directory", "institution"} <= detail["properties"].keys()
    variants = detail["properties"]["details"]["anyOf"]
    assert {"type": "null"} in variants
    assert {"$ref": "#/components/schemas/CreatedAdmin"} in variants
    keys = {"error_code", "error_message"}
    errors = [resolve(v) for v in variants if keys <= set(resolve(v).get("required", []))]
    assert errors
    for variant in errors:
        assert variant["additionalProperties"] is False
        for field in keys:
            assert resolve(variant["properties"][field])["type"] == "string"
    assert "details" not in schemas["LogRow"]["properties"]
