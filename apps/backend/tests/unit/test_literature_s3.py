"""S3 public GET surface and sensitive headers are fixed independently of implementation."""

import pytest

from app.api import access
from app.main import create_app

OPS = {
    "options": "get_literature_options",
    "counts": "count_literature",
    "results": "list_literature_results",
}


@pytest.mark.parametrize("name", OPS)
def test_search_contract(name):
    doc = create_app().openapi()
    path = "/api/v1/literature-" + name
    assert path in doc["paths"]
    assert set(doc["paths"][path]) == {"get"}
    op = doc["paths"][path]["get"]
    assert op["operationId"] == OPS[name] and OPS[name] in access.BUSINESS
    assert op["security"] == [{"AdminSession": []}] and "requestBody" not in op
    codes = {"200", "401", "403", "422", "500", "503"}
    hdr = set()
    fields = set()
    required = set()
    if name != "options":
        codes |= {"409", "429", "502", "504"}
        assert "Retry-After" in op["responses"]["429"]["headers"]
        hdr.add("x-literature-terms")
        fields |= {
            "source_id",
            "source_version",
            "disease_id",
            "disease_version",
            "year_from",
            "year_to",
            "languages",
            "publication_types",
            "sources",
            "licenses",
            "open_access",
            "in_epmc",
        }
        required |= {"source_id", "source_version"}
    if name == "results":
        fields.add("page_size")
        hdr.add("x-literature-cursor")
    params = op.get("parameters", [])
    assert len(params) == len(hdr) + len(fields)
    assert {p["name"].lower() for p in params if p["in"] == "header"} == hdr
    assert {p["name"] for p in params if p["in"] == "query"} == fields
    assert {p["name"] for p in params if p.get("required")} == required
    assert codes <= op["responses"].keys()
    assert "application/json" in op["responses"]["200"]["content"]
