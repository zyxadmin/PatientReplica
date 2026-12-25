from app.modules.rbac.definition import Menu, Module, Permission

KNOWLEDGE = Menu(2, "knowledge", "知识库管理")
LITERATURE = Module(KNOWLEDGE, 1, "literature", "文献检索")
SOURCES = Module(KNOWLEDGE, 2, "literature_sources", "数据源管理")

SEARCH = "literature.search"
MANAGE = "literature.manage_diseases"
VIEW = "literature_sources.view"
EDIT = "literature_sources.edit"
TEST = "literature_sources.test"
CHANGE_STATUS = "literature_sources.change_status"

PERMISSIONS = (
    Permission(SEARCH, "检索及查看文献", (), LITERATURE, 1),
    Permission(MANAGE, "维护病种与关键词", (SEARCH,), LITERATURE, 2),
    Permission(VIEW, "查看数据源", (), SOURCES, 1),
    Permission(EDIT, "编辑数据源配置", (VIEW,), SOURCES, 2),
    Permission(TEST, "测试连接", (VIEW,), SOURCES, 3),
    Permission(CHANGE_STATUS, "启用及停用数据源", (VIEW,), SOURCES, 4),
)
