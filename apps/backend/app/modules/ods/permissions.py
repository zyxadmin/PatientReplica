from app.modules.rbac.definition import DATA_CENTER, Module, Permission

VIEW = "ods.view"
VIEW_RECORDS = "ods.view_records"
UPLOAD = "ods.upload"
REPROCESS = "ods.reprocess"
VOID = "ods.void"
MODULE = Module(menu=DATA_CENTER, order=2, key="ods", name="原始数据管理")
PERMISSIONS = (
    Permission(VIEW, "查看概况", (), MODULE, 1),
    Permission(VIEW_RECORDS, "查看原始数据", (VIEW,), MODULE, 2),
    Permission(UPLOAD, "上传文件", (VIEW,), MODULE, 3),
    Permission(REPROCESS, "重新处理", (VIEW,), MODULE, 4),
    Permission(VOID, "作废", (VIEW,), MODULE, 5),
)
