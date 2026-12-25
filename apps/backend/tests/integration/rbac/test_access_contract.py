"""Authorization contract independent of the application's actual router declarations."""

from importlib import import_module
from importlib.util import find_spec

import httpx
import pytest
from fastapi import APIRouter

from app import main
from app.api import dependencies

PREFIX = "/api/v1"
SELF_ACCESS = "/admin-users/me/permissions"
MI = "/medical-institutions"
VIEW = "medical_institutions.view"
REQUIRES = {
    VIEW: (),
    "medical_institutions.create": (),
    "medical_institutions.update": (VIEW,),
    "medical_institutions.change_status": (VIEW,),
    "ods.view": (),
    "ods.view_records": ("ods.view",),
    "ods.upload": ("ods.view",),
    "ods.reprocess": ("ods.view",),
    "ods.void": ("ods.view",),
    "literature.search": (),
    "literature.manage_diseases": ("literature.search",),
    "literature_sources.view": (),
    "literature_sources.edit": ("literature_sources.view",),
    "literature_sources.test": ("literature_sources.view",),
    "literature_sources.change_status": ("literature_sources.view",),
}

BASIC = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("POST", "/login-captchas"),
    ("POST", "/sessions"),
    ("GET", "/sessions/current"),
    ("DELETE", "/sessions/current"),
    ("GET", "/admin-users/me"),
    ("PATCH", "/admin-users/me/password"),
    ("GET", SELF_ACCESS),
}
ACCOUNT_WRITES = {("PATCH", "/admin-users/{id}"), ("PATCH", "/admin-users/{id}/status")}
READS = {("GET", MI + tail) for tail in ("", "/summary", "/{id}")}
SYSTEM = {
    ("POST", "/registration-captchas"),
    ("POST", "/admin-users"),
    ("GET", "/admin-users"),
    ("GET", "/admin-users/options"),
    ("GET", "/admin-users/{id}"),
    *(("GET", "/operation-logs" + tail) for tail in ("", "/summary", "/definitions", "/{id}")),
}
BUSINESS = {
    ("GET", "/ods/institution-options"),
    ("POST", MI),
    ("GET", MI + "/next-code"),
    ("PATCH", MI + "/{id}"),
    ("PATCH", MI + "/{id}/status"),
    *(
        ("GET", "/ods/" + tail)
        for tail in (
            "summary",
            "import-batches",
            "import-batches/{batch_id}",
            "import-batches/{batch_id}/files",
            "files/{file_id}",
            "files/{file_id}/sheets",
            "files/{file_id}/field-dictionary",
            "files/{file_id}/tasks",
            "sheets/{sheet_id}",
            "sheets/{sheet_id}/records",
            "import-tasks/{task_id}",
            "import-errors",
            "import-errors/{error_id}",
        )
    ),
    *(
        ("POST", "/ods/" + tail)
        for tail in (
            "import-batches",
            "files/{file_id}/rescan",
            "files/{file_id}/retry-failed-rows",
            "files/{file_id}/void",
            "import-batches/{batch_id}/void",
        )
    ),
}


DIRECTORY = {
    ("GET", "/permissions/tree"),
    ("PUT", "/roles/{id}/permissions"),
    *((verb, root) for root in ("/departments", "/roles") for verb in ("GET", "POST")),
    *(
        (verb, root + "/{id}")
        for root in ("/departments", "/roles")
        for verb in ("GET", "PATCH", "DELETE")
    ),
}


LITERATURE = {
    ("GET", "/literature-options"),
    ("GET", "/literature-counts"),
    ("GET", "/literature-results"),
    ("GET", "/literature-sources"),
    ("PATCH", "/literature-sources/{id}"),
    ("POST", "/literature-sources/{id}/test"),
    ("PATCH", "/literature-sources/{id}/status"),
    ("GET", "/literature-diseases"),
    ("POST", "/literature-diseases"),
    ("PATCH", "/literature-diseases/{id}"),
}


def test_every_operation_classified():
    paths = main.create_app().openapi()["paths"]
    operations = {
        (verb.upper(), path)
        for path, item in paths.items()
        for verb in item
        if verb in {"get", "post", "patch", "put", "delete", "head", "options", "trace"}
    }
    expected = BASIC | SYSTEM | READS | BUSINESS | ACCOUNT_WRITES | DIRECTORY
    assert (
        len(expected)
        == sum(map(len, [BASIC, SYSTEM, READS, BUSINESS, ACCOUNT_WRITES, DIRECTORY]))
        == 58
    )
    assert expected.isdisjoint(LITERATURE) and len(LITERATURE) == 10
    assert operations == {(verb, PREFIX + path) for verb, path in expected | LITERATURE}


def test_access_contract_and_denials():
    document = main.create_app().openapi()
    paths = document["paths"]
    missing = []
    for verb, path in sorted(SYSTEM | READS | BUSINESS | ACCOUNT_WRITES | DIRECTORY | LITERATURE):
        op = paths[PREFIX + path][verb.lower()]
        if (
            op.get("security") != [{"AdminSession": []}]
            or not {"401", "403", "503"} <= op["responses"].keys()
        ):
            missing.append((verb, path))
    assert not missing, missing
    op = paths[PREFIX + SELF_ACCESS]["get"]
    assert op["security"] == [{"AdminSession": []}]
    assert {"200", "401", "503"} <= op["responses"].keys()

    def resolve(schema):
        if "$ref" in schema:
            return document["components"]["schemas"][schema["$ref"].split("/")[-1]]
        return schema

    result = resolve(op["responses"]["200"]["content"]["application/json"]["schema"])
    body = resolve(result["properties"]["data"])
    assert set(body["required"]) == set(body["properties"]) == {"is_admin", "permissions"}
    assert body["properties"]["is_admin"]["type"] == "boolean"
    permissions = body["properties"]["permissions"]
    assert permissions["type"] == "array" and permissions["items"]["type"] == "string"


def test_unclassified_route_rejected(monkeypatch):
    router = APIRouter()
    router.include_router(main.router)

    @router.get(PREFIX + "/unclassified-test", operation_id="unclassified_test")
    async def unclassified():
        return {}

    monkeypatch.setattr(main, "router", router)
    with pytest.raises((ValueError, RuntimeError), match="unclassified"):
        main.create_app().openapi()


@pytest.mark.asyncio
async def test_hidden_unclassified_route_never_runs(monkeypatch):
    router = APIRouter()
    router.include_router(main.router)
    path = PREFIX + "/hidden-unclassified-test"
    executed = []

    @router.get(path, include_in_schema=False)
    async def hidden():
        executed.append(True)
        return {"secret": True}

    monkeypatch.setattr(main, "router", router)
    try:
        app = main.create_app()
    except (ValueError, RuntimeError) as error:
        assert "unclassified" in str(error).lower()
        return
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.get(path)
    assert not executed
    assert response.status_code in {403, 404}


def permission_guard():
    guard = getattr(dependencies, "require_permission", None)
    assert callable(guard), "S2 permission dependency is absent"
    return guard


def test_unregistered_route_permission_rejected():
    guard = permission_guard()
    with pytest.raises(ValueError):
        guard("unregistered.action")


def catalog_module():
    name = "app.modules.rbac.permissions"
    assert find_spec(name) is not None, "S2 permission catalog is absent"
    return import_module(name)


def test_registered_leaf_dependencies_and_expansion():
    module = catalog_module()
    leaves = module.PERMISSIONS
    assert len(leaves) == len(REQUIRES)
    assert {p.code: tuple(p.requires) for p in leaves} == REQUIRES
    old_selection = set(REQUIRES)
    catalog = module.build_catalog([*leaves, module.Permission(code="demo.new", name="New")])
    assert set(catalog.effective(is_admin=True, grants={})) == old_selection | {"demo.new"}
    assert set(catalog.effective(is_admin=False, grants={1: old_selection})) == old_selection
    for code, required in REQUIRES.items():
        if required:
            assert not catalog.effective(is_admin=False, grants={1: {code}})
            assert set(
                catalog.effective(is_admin=False, grants={1: {code}, 2: set(required)})
            ) == set(required)
    assert not catalog.effective(is_admin=False, grants={1: {"obsolete.action"}})


@pytest.mark.parametrize("invalid", ["duplicate", "unknown", "cycle"])
def test_invalid_catalog(invalid):
    module = catalog_module()
    leaf = module.Permission
    a = leaf(code="demo.a", name="A", requires=("demo.b",))
    b = leaf(code="demo.b", name="B")
    definitions = {
        "duplicate": [b, b],
        "unknown": [a],
        "cycle": [a, leaf(code="demo.b", name="B", requires=("demo.a",))],
    }
    with pytest.raises(ValueError):
        module.build_catalog(definitions[invalid])
