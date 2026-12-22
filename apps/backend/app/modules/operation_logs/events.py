"""Only explicitly registered business actions may cross the broker boundary."""

from dataclasses import dataclass
from typing import Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    StrictBool,
    field_validator,
    model_validator,
)


class SafeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class CreatedAdmin(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    username: str = Field(pattern=r"^[a-z0-9_]{4,30}$")
    real_name: str = Field(min_length=1, max_length=50)


class InstitutionSnapshot(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    institution_code: str = Field(pattern=r"^MI[0-9]{6}$")
    institution_name: str = Field(min_length=1, max_length=128)

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if int(value) >= 2**64:
            raise ValueError("Invalid institution ID")
        return value


@dataclass(frozen=True)
class Definition:
    action: str
    module: str
    name: str
    detail_type: type[CreatedAdmin | InstitutionSnapshot] | None = None
    record_failure: bool = False


# Never repurpose retired codes. Historical rows resolve through this catalog.
MODULES = {
    "auth": "身份认证",
    "admin_users": "管理员管理",
    "medical_institutions": "医疗机构",
    "ods": "原始数据管理",
}
ODS_CREATE_BATCH = "ods.create_import_batch"
ODS_RESCAN_FILE = "ods.rescan_file"
ODS_RETRY_FAILED_ROWS = "ods.retry_failed_rows"
ODS_VOID_FILE = "ods.void_file"
ODS_VOID_BATCH = "ods.void_import_batch"
LOGIN = "auth.login"
LOGOUT = "auth.logout"
CREATE = "admin_users.create"
CHANGE_PASSWORD = "admin_users.change_own_password"
INSTITUTION_CREATE = "medical_institutions.create"
INSTITUTION_UPDATE = "medical_institutions.update"
INSTITUTION_ENABLE = "medical_institutions.enable"
INSTITUTION_DISABLE = "medical_institutions.disable"


def _catalog(*items: Definition) -> dict[str, Definition]:
    result: dict[str, Definition] = {}
    for item in items:
        if item.action in result or item.module not in MODULES:
            raise ValueError("Invalid operation definition")
        result[item.action] = item
    return result


DEFINITIONS = _catalog(
    Definition(LOGIN, "auth", "登录"),
    Definition(LOGOUT, "auth", "主动退出"),
    Definition(CREATE, "admin_users", "创建管理员", CreatedAdmin),
    Definition(CHANGE_PASSWORD, "admin_users", "修改本人密码"),
    Definition(INSTITUTION_CREATE, "medical_institutions", "新增医疗机构", InstitutionSnapshot),
    Definition(INSTITUTION_UPDATE, "medical_institutions", "编辑医疗机构", InstitutionSnapshot),
    Definition(INSTITUTION_ENABLE, "medical_institutions", "启用医疗机构", InstitutionSnapshot),
    Definition(INSTITUTION_DISABLE, "medical_institutions", "停用医疗机构", InstitutionSnapshot),
    Definition(ODS_CREATE_BATCH, "ods", "创建导入批次"),
    Definition(ODS_RESCAN_FILE, "ods", "重新扫描原件"),
    Definition(ODS_RETRY_FAILED_ROWS, "ods", "重试失败行"),
    Definition(ODS_VOID_FILE, "ods", "作废文件"),
    Definition(ODS_VOID_BATCH, "ods", "作废导入批次"),
)


class Event(SafeModel):
    event_id: UUID
    operator_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    operator_name: str = Field(min_length=1, max_length=50)
    ip_address: IPvAnyAddress | None
    action: str
    success: StrictBool
    details: CreatedAdmin | InstitutionSnapshot | None
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    created_at: AwareDatetime

    @model_validator(mode="after")
    def check_contract(self) -> Self:
        definition = DEFINITIONS.get(self.action)
        if not definition or (not self.success and not definition.record_failure):
            raise ValueError("Operation not enabled")
        if definition.detail_type is None:
            if self.details is not None:
                raise ValueError("Unexpected operation details")
        elif not isinstance(self.details, definition.detail_type):
            raise ValueError("Invalid operation details")
        return self
