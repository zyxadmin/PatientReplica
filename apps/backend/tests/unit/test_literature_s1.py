"""D4: explicit additions to the historic permission tree and HTTP surface."""

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from app.api import access
from app.core.exceptions import ApplicationError
from app.main import create_app
from app.modules.rbac import directory
from app.modules.rbac.permissions import CATALOG
from tests.integration.rbac.test_access_contract import (
    ACCOUNT_WRITES,
    BASIC,
    BUSINESS,
    DIRECTORY,
    PREFIX,
    READS,
    REQUIRES,
    SYSTEM,
)
from tests.unit.test_permission_tree import EXPECTED

SEARCH = "literature.search"
MANAGE = "literature.manage_diseases"
VIEW = "literature_sources.view"
NEW = {
    SEARCH: (),
    MANAGE: (SEARCH,),
    VIEW: (),
    "literature_sources.edit": (VIEW,),
    "literature_sources.test": (VIEW,),
    "literature_sources.change_status": (VIEW,),
}
PATH = "/literature-diseases"
OPERATIONS = {
    ("GET", PATH): "list_literature_diseases",
    ("POST", PATH): "create_literature_disease",
    ("PATCH", PATH + "/{id}"): "update_literature_disease",
}


def test_s1_tree_and_public_example():
    tree = [menu.model_dump() for menu in directory.tree()]
    assert tree[:1] == EXPECTED[:1]
    assert len(tree) == 2
    assert tree[1]["name"] == "知识库管理"
    groups = tree[1]["children"]
    assert [group["name"] for group in groups] == ["文献检索", "数据源管理"]
    for group, prefix in zip(groups, ("literature.", "literature_sources."), strict=True):
        leaves = group["children"]
        expected = {code: deps for code, deps in NEW.items() if code.startswith(prefix)}
        assert len(leaves) == len(expected) and all(item["name"] for item in leaves)
        assert {item["code"]: tuple(item["requires"]) for item in leaves} == expected
    assert CATALOG.codes == set(REQUIRES) | set(NEW)
    assert CATALOG.effective(is_admin=True, grants={}) == CATALOG.codes
    op = create_app().openapi()["paths"][PREFIX + "/permissions/tree"]["get"]
    assert op["responses"]["200"]["content"]["application/json"]["example"]["data"] == tree


@pytest.mark.parametrize(("code", "deps"), NEW.items())
def test_s1_permissions_cannot_borrow_dependencies(code, deps):
    complete = {code, *deps}
    assert directory.checked(list(complete)) == complete
    assert CATALOG.effective(is_admin=False, grants={1: complete}) == complete
    if deps:
        with pytest.raises(ApplicationError) as error:
            directory.checked([code])
        assert error.value.status == 422
        assert CATALOG.effective(is_admin=False, grants={1: {code}, 2: set(deps)}) == set(deps)


def test_s1_registered_routes_include_no_hidden_or_duplicate_operations():
    app = create_app()
    old = BASIC | SYSTEM | BUSINESS | ACCOUNT_WRITES | READS | DIRECTORY
    assert len(old) == 58
    sources = {
        ("GET", "/literature-sources"),
        ("PATCH", "/literature-sources/{id}"),
        ("POST", "/literature-sources/{id}/test"),
        ("PATCH", "/literature-sources/{id}/status"),
    }
    assert len(old | set(OPERATIONS)) == 61
    assert len(old | set(OPERATIONS) | sources) == 65
    queries = {
        ("GET", "/literature-options"),
        ("GET", "/literature-counts"),
        ("GET", "/literature-results"),
    }
    expected = {(verb, PREFIX + path) for verb, path in old | set(OPERATIONS) | sources | queries}
    assert len(expected) == 68
    actual = [
        (verb, route.path)
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
        for verb in route.methods
    ]
    assert len(actual) == len(expected) and set(actual) == expected
    paths = app.openapi()["paths"]
    ops = {(v.upper(), p): op for p, item in paths.items() for v, op in item.items()}
    assert ops.keys() == expected
    assert len({op["operationId"] for op in ops.values()}) == len(expected)
    for (verb, path), name in OPERATIONS.items():
        op = ops[verb, PREFIX + path]
        assert name == op["operationId"] and name in access.BUSINESS
        assert op["security"] == [{"AdminSession": []}]
        assert {"401", "403", "422", "503"} <= op["responses"].keys()
        if verb != "GET":
            assert "409" in op["responses"]
            assert any(
                p["name"].lower() == "x-csrf-token" and p["required"] for p in op["parameters"]
            )
        assert ("201" if verb == "POST" else "200") in op["responses"]
