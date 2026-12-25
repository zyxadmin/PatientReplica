"""Public display hierarchy is independent of permission evaluation order."""

from dataclasses import replace

import pytest

from app.core.exceptions import ApplicationError
from app.main import create_app
from app.modules.rbac import directory
from app.modules.rbac.permissions import CATALOG

VIEW = "medical_institutions.view"
OVERVIEW = "ods.view"
EXPECTED = [
    {
        "key": "data_center",
        "name": "数据中心",
        "children": [
            {
                "key": "medical_institutions",
                "name": "医疗机构",
                "children": [
                    {"code": VIEW, "name": "查看机构", "requires": []},
                    {"code": "medical_institutions.create", "name": "新增机构", "requires": []},
                    {"code": "medical_institutions.update", "name": "编辑机构", "requires": [VIEW]},
                    {
                        "code": "medical_institutions.change_status",
                        "name": "变更机构状态",
                        "requires": [VIEW],
                    },
                ],
            },
            {
                "key": "ods",
                "name": "原始数据管理",
                "children": [
                    {"code": OVERVIEW, "name": "查看概况", "requires": []},
                    {"code": "ods.view_records", "name": "查看原始数据", "requires": [OVERVIEW]},
                    {"code": "ods.upload", "name": "上传文件", "requires": [OVERVIEW]},
                    {"code": "ods.reprocess", "name": "重新处理", "requires": [OVERVIEW]},
                    {"code": "ods.void", "name": "作废", "requires": [OVERVIEW]},
                ],
            },
        ],
    }
]


EXPECTED.append(
    {
        "key": "knowledge",
        "name": "知识库管理",
        "children": [
            {
                "key": "literature",
                "name": "文献检索",
                "children": [
                    {"code": "literature.search", "name": "检索及查看文献", "requires": []},
                    {
                        "code": "literature.manage_diseases",
                        "name": "维护病种与关键词",
                        "requires": ["literature.search"],
                    },
                ],
            },
            {
                "key": "literature_sources",
                "name": "数据源管理",
                "children": [
                    {"code": "literature_sources.view", "name": "查看数据源", "requires": []},
                    {
                        "code": "literature_sources.edit",
                        "name": "编辑数据源配置",
                        "requires": ["literature_sources.view"],
                    },
                    {
                        "code": "literature_sources.test",
                        "name": "测试连接",
                        "requires": ["literature_sources.view"],
                    },
                    {
                        "code": "literature_sources.change_status",
                        "name": "启用及停用数据源",
                        "requires": ["literature_sources.view"],
                    },
                ],
            },
        ],
    }
)


def test_tree_matches_navigation_and_catalog(monkeypatch):
    assert [menu.model_dump() for menu in directory.tree()] == EXPECTED
    leaves = [
        item for menu in EXPECTED for module in menu["children"] for item in module["children"]
    ]
    codes = [leaf["code"] for leaf in leaves]
    assert len(codes) == len(set(codes)) == 15
    assert set(codes) == CATALOG.codes == directory.checked(codes)
    assert CATALOG.effective(is_admin=True, grants={}) == set(codes)
    shuffled = replace(CATALOG, ordered=tuple(reversed(CATALOG.ordered)))
    monkeypatch.setattr(directory, "CATALOG", shuffled)
    assert [menu.model_dump() for menu in directory.tree()] == EXPECTED


@pytest.mark.parametrize(
    "key",
    ["data_center", "medical_institutions", "ods", "knowledge", "literature", "literature_sources"],
)
def test_parent_key_never_grants_access(key):
    with pytest.raises(ApplicationError) as exc:
        directory.checked([key, VIEW])
    assert (exc.value.status, exc.value.code) == (422, "INVALID_PERMISSION")
    assert not CATALOG.effective(is_admin=False, grants={10: {key}})


def tree_contract():
    doc = create_app().openapi()
    op = doc["paths"]["/api/v1/permissions/tree"]["get"]
    assert op["operationId"] == "get_permission_tree"
    assert op["security"] == [{"AdminSession": []}]
    return doc["components"]["schemas"], op["responses"]["200"]["content"]["application/json"]


def test_tree_example():
    _, media = tree_contract()
    assert media["example"]["code"] == "SUCCESS"
    assert media["example"]["data"] == EXPECTED


def test_tree_response_schema():
    schemas, media = tree_contract()

    def resolve(ref):
        return schemas[ref["$ref"].rsplit("/", 1)[-1]]

    items = resolve(media["schema"])["properties"]["data"]
    for _ in range(2):
        assert items["type"] == "array"
        branch = resolve(items["items"])
        assert set(branch["required"]) == set(branch["properties"]) == {"key", "name", "children"}
        for attr in ("key", "name"):
            assert branch["properties"][attr]["type"] == "string"
        items = branch["properties"]["children"]
    assert items["type"] == "array"
    leaf = resolve(items["items"])
    assert set(leaf["required"]) == set(leaf["properties"]) == {"code", "name", "requires"}
    for attr in ("code", "name"):
        assert leaf["properties"][attr]["type"] == "string"
    requires = leaf["properties"]["requires"]
    assert requires["type"] == "array" and requires["items"]["type"] == "string"
