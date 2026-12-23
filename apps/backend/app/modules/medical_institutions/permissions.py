from app.modules.rbac.definition import DATA_CENTER, Module, Permission

VIEW = "medical_institutions.view"
CREATE = "medical_institutions.create"
UPDATE = "medical_institutions.update"
CHANGE_STATUS = "medical_institutions.change_status"
MODULE = Module(menu=DATA_CENTER, order=1, key="medical_institutions", name="医疗机构")
PERMISSIONS = (
    Permission(VIEW, "查看机构", (), MODULE, 1),
    Permission(CREATE, "新增机构", (), MODULE, 2),
    Permission(UPDATE, "编辑机构", (VIEW,), MODULE, 3),
    Permission(CHANGE_STATUS, "变更机构状态", (VIEW,), MODULE, 4),
)
