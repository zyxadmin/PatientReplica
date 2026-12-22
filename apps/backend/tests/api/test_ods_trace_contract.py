"""Additive contract only. Existing route, security and query assertions still apply."""

from copy import deepcopy

import pytest

from scripts.export_openapi import render
from tests.api.test_ods_contract import RECORDS, data, fields, item, nullable, operation, params
from tests.api.test_ods_contract import doc as doc

FILE = "get_ods_file"
NUMBER = "X-ODS-Patient-No"
FID = "X-ODS-File-Id"


def test_file_query_parameters_remain_empty(doc):
    assert params(doc, FILE, "query") == {}


@pytest.mark.parametrize(("op", "name"), [(FILE, NUMBER), (RECORDS, NUMBER), (RECORDS, FID)])
def test_optional_trace_header_and_export_guard(doc, op, name):
    h = params(doc, op, "header")
    assert name in h and not h[name].get("required", False)
    schema = h[name]["schema"]
    if "anyOf" in schema:
        schema = nullable(doc, schema)
    assert schema["type"] == "string"
    assert h[name].get("description")
    if name == NUMBER:
        assert "base64url" in h[name]["description"].lower()
    render(doc)
    broken = deepcopy(doc)
    operation(broken, op)["parameters"].remove(params(broken, op, "header")[name])
    with pytest.raises((ValueError, KeyError)):
        render(broken)


def test_trace_shape_and_export_guard(doc):
    detail = data(doc, FILE)
    assert "patient_trace" in detail["properties"]
    assert "patient_trace" not in detail["required"]
    trace = nullable(doc, detail["properties"]["patient_trace"])
    top = fields(doc, trace, "matched_total complete warnings sheets domains")
    assert top["complete"]["type"] == "boolean"
    assert top["matched_total"]["type"] == "integer"
    assert top["warnings"]["type"] == "array"
    sheet = fields(
        doc,
        item(doc, top["sheets"]),
        "sheet_id sheet_no sheet_name data_domain queryable matched_count reason first_cursor",
    )
    assert sheet["sheet_id"]["type"] == "string" and sheet["sheet_no"]["type"] == "integer"
    assert sheet["queryable"]["type"] == "boolean"
    assert nullable(doc, sheet["matched_count"])["type"] == "integer"
    assert nullable(doc, sheet["first_cursor"])["type"] == "string"
    assert nullable(doc, sheet["data_domain"])["type"] == "string"
    domain = fields(doc, item(doc, top["domains"]), "data_domain matched_count complete")
    assert domain["complete"]["type"] == "boolean" and domain["matched_count"]["type"] == "integer"
    render(doc)
    broken = deepcopy(doc)
    del data(broken, FILE)["properties"]["patient_trace"]
    with pytest.raises((ValueError, KeyError)):
        render(broken)
