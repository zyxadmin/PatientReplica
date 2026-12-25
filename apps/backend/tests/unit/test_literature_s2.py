"""Public contract, independent of the production route table and event registry."""

import pytest

from app.api import access
from app.main import create_app
from app.modules.operation_logs.events import DEFINITIONS

ROOT = "/api/v1/literature-sources"
OPS = [
    ("get", "", "list_literature_sources"),
    ("patch", "/{id}", "update_literature_source"),
    ("post", "/{id}/test", "test_literature_source"),
    ("patch", "/{id}/status", "set_literature_source_status"),
]


@pytest.mark.parametrize(("method", "suffix", "operation"), OPS, ids=[op[-1] for op in OPS])
def test_source_contract(method, suffix, operation):
    doc = create_app().openapi()
    assert ROOT + suffix in doc["paths"]
    op = doc["paths"][ROOT + suffix][method]
    assert op["operationId"] == operation and operation in access.BUSINESS
    assert op["security"] == [{"AdminSession": []}]
    codes = {"200", "401", "403", "422", "500", "503"}
    if method != "get":
        codes |= {"404", "409"}
        assert any(
            p["in"] == "header" and p["name"].lower() == "x-csrf-token" and p["required"]
            for p in op["parameters"]
        )
        schema = op["requestBody"]["content"]["application/json"]["schema"]
        model = doc["components"]["schemas"][schema["$ref"].split("/")[-1]]
        assert model["additionalProperties"] is False and "version" in model["required"]
        if suffix.endswith("/test"):
            codes |= {"429", "502", "504"}
            assert set(model["properties"]) == {"version"}
        elif suffix.endswith("/status"):
            assert set(model["properties"]) == set(model["required"]) == {"version", "enabled"}
        else:
            assert "enabled" not in model["properties"]
    assert codes <= op["responses"].keys()
    assert "application/json" in op["responses"]["200"]["content"]


def test_actions_and_failure_support():
    actions = {name for name in DEFINITIONS if name.startswith("literature_sources.")}
    assert actions == {
        "literature_sources." + action for action in ("enable", "disable", "test", "update")
    }
    assert all(DEFINITIONS[name].record_failure for name in actions)
