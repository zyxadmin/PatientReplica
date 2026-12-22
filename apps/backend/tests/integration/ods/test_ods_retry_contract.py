"""4C additive contract. This file can run without the stack."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.api.test_ods_contract import data, nullable, operation, params
from tests.api.test_ods_contract import doc as doc
from tests.unit.test_operation_events import ACTIONS, payload


@pytest.mark.parametrize("name", ["retry_ods_failed_rows", "rescan_ods_file"])
def test_optional_predecessor(doc, name):
    op = operation(doc, name)
    assert (
        "requestBody" not in op
        and {"202", "401", "403", "404", "409", "422", "503"} <= op["responses"].keys()
    )
    query = params(doc, name, "query")
    assert set(query) == {"expected_latest_task_id"}
    param = query["expected_latest_task_id"]
    assert not param["required"]
    identity = nullable(doc, param["schema"])
    assert identity["type"] == "string" and identity["pattern"] == r"^[1-9][0-9]{0,19}$"


def test_advice_contract(doc):
    model = data(doc, "get_ods_file")
    fields = {"recommended_action", "action_block_reason", "latest_task_id"}
    assert fields <= model["properties"].keys()
    assert fields.isdisjoint(model["required"])

    def value(key):
        return nullable(doc, model["properties"][key])

    assert set(value("recommended_action")["enum"]) == {"RETRY_FAILED_ROWS", "RESCAN"}
    assert set(value("action_block_reason")["enum"]) == {
        "ACTIVE_TASK",
        "VOIDED",
        "NO_ACTION",
        "STRUCTURE_ERROR",
        "ORIGINAL_INVALID",
        "RESOURCE_LIMIT",
        "CONTENT_CONFLICT",
        "NOT_READY",
    }
    assert value("latest_task_id")["type"] == "string"
    assert value("latest_task_id")["pattern"] == r"^[1-9][0-9]{0,19}$"


def test_export_matches_application(doc):
    path = Path(__file__).resolve().parents[5] / "packages/contracts/admin-api/openapi.json"
    assert json.loads(path.read_text(encoding="utf-8")) == doc


def test_retry_event_extension():
    from app.modules.operation_logs.events import DEFINITIONS, Event

    action = "ods.retry_failed_rows"
    expected = ACTIONS | {action: ("ods", "重试失败行")}
    assert len(expected) == 13
    assert {d.action: (d.module, d.name) for d in DEFINITIONS.values()} == expected
    assert not DEFINITIONS[action].record_failure
    event = payload() | dict(action=action, details=None)
    assert Event.model_validate(event).model_dump(mode="json") == event
    for other in (dict(details={"row": 6}), dict(success=False)):
        with pytest.raises(ValidationError):
            Event.model_validate(event | other)
