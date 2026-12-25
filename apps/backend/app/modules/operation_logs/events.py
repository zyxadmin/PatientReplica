"""Only explicitly registered business actions may cross the broker boundary."""

from dataclasses import dataclass
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    StrictBool,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.modules.admin_users.schema import AdminId


class SafeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class FailureDetail(SafeModel):
    error_code: str = Field(strict=True)
    error_message: str = Field(strict=True)


class CreatedAdmin(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    username: str = Field(pattern=r"^[a-z0-9_]{4,30}$")
    real_name: str = Field(min_length=1, max_length=50)


_Host = Annotated[str, Field(max_length=253, pattern=r"^(?:[a-z0-9-]+\.)+[a-z]{2,63}$")]
_Version = Annotated[int, Field(strict=True, gt=0, le=2147483647)]


class SourceChange(SafeModel):
    id: AdminId
    before_version: _Version
    after_version: _Version
    before_host: _Host | None
    after_host: _Host | None
    before_website: _Host | None
    after_website: _Host | None
    before_enabled: StrictBool
    after_enabled: StrictBool
    api_changed: StrictBool
    website_changed: StrictBool
    name_changed: StrictBool
    remark_changed: StrictBool
    before_timeout: int = Field(strict=True, ge=3, le=20)
    after_timeout: int = Field(strict=True, ge=3, le=20)


class DiseaseChange(SafeModel):
    id: AdminId
    before_enabled: StrictBool | None
    after_enabled: StrictBool
    keywords_changed: StrictBool
    aliases_changed: StrictBool
    name_changed: StrictBool


class AccountChange(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    changed_fields: list[Literal["real_name", "phone", "email"]] | None = None
    is_admin: StrictBool | None = None
    status: int | None = Field(None, strict=True, ge=0, le=1)


class MembershipChange(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    added_departments: list[AdminId]
    removed_departments: list[AdminId]
    added_roles: list[AdminId]
    removed_roles: list[AdminId]


class DirectoryChange(SafeModel):
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    name: str | None = Field(None, min_length=1, max_length=100)
    status: int | None = Field(None, strict=True, ge=0, le=1)
    changed_fields: list[Literal["name", "description"]] | None = None
    added: list[str] | None = None
    removed: list[str] | None = None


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
    detail_type: (
        type[
            CreatedAdmin
            | AccountChange
            | InstitutionSnapshot
            | DirectoryChange
            | MembershipChange
            | DiseaseChange
            | SourceChange
        ]
        | None
    ) = None
    record_failure: bool = False


# Never repurpose retired codes. Historical rows resolve through this catalog.
MODULES = {
    "literature_sources": "数据源管理",
    "literature_diseases": "文献病种",
    "departments": "部门管理",
    "roles": "角色管理",
    "auth": "身份认证",
    "admin_users": "管理员管理",
    "medical_institutions": "医疗机构",
    "ods": "原始数据管理",
}
DISEASE_CREATE = "literature_diseases.create"
DISEASE_UPDATE = "literature_diseases.update"
DISEASE_ENABLE = "literature_diseases.enable"
DISEASE_DISABLE = "literature_diseases.disable"
SOURCE_UPDATE = "literature_sources.update"
SOURCE_TEST = "literature_sources.test"
SOURCE_ENABLE = "literature_sources.enable"
SOURCE_DISABLE = "literature_sources.disable"
ODS_CREATE_BATCH = "ods.create_import_batch"
ODS_RESCAN_FILE = "ods.rescan_file"
ODS_RETRY_FAILED_ROWS = "ods.retry_failed_rows"
ODS_VOID_FILE = "ods.void_file"
ODS_VOID_BATCH = "ods.void_import_batch"
LOGIN = "auth.login"
LOGOUT = "auth.logout"
MEMBER = "admin_users.update_memberships"
CREATE = "admin_users.create"
UPDATE = "admin_users.update"
GRANT = "admin_users.grant_admin"
REVOKE = "admin_users.revoke_admin"
ENABLE = "admin_users.enable"
DISABLE = "admin_users.disable"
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
    Definition(SOURCE_UPDATE, "literature_sources", "编辑数据源配置", SourceChange, True),
    Definition(SOURCE_TEST, "literature_sources", "测试连接", SourceChange, True),
    Definition(SOURCE_ENABLE, "literature_sources", "启用数据源", SourceChange, True),
    Definition(SOURCE_DISABLE, "literature_sources", "停用数据源", SourceChange, True),
    Definition(DISEASE_CREATE, "literature_diseases", "新增病种", DiseaseChange, True),
    Definition(DISEASE_UPDATE, "literature_diseases", "编辑病种", DiseaseChange, True),
    Definition(DISEASE_ENABLE, "literature_diseases", "启用病种", DiseaseChange, True),
    Definition(DISEASE_DISABLE, "literature_diseases", "停用病种", DiseaseChange, True),
    Definition(MEMBER, "admin_users", "调整账号归属", MembershipChange, True),
    Definition("departments.create", "departments", "创建部门", DirectoryChange, True),
    Definition("departments.update", "departments", "编辑部门", DirectoryChange, True),
    Definition("departments.enable", "departments", "启用部门", DirectoryChange, True),
    Definition("departments.disable", "departments", "停用部门", DirectoryChange, True),
    Definition("departments.delete", "departments", "删除部门", DirectoryChange, True),
    Definition("roles.create", "roles", "创建角色", DirectoryChange, True),
    Definition("roles.update", "roles", "编辑角色", DirectoryChange, True),
    Definition("roles.enable", "roles", "启用角色", DirectoryChange, True),
    Definition("roles.disable", "roles", "停用角色", DirectoryChange, True),
    Definition("roles.delete", "roles", "删除角色", DirectoryChange, True),
    Definition("roles.update_permissions", "roles", "更新角色权限", DirectoryChange, True),
    Definition(LOGIN, "auth", "登录"),
    Definition(LOGOUT, "auth", "主动退出"),
    Definition(CREATE, "admin_users", "创建账号", CreatedAdmin, True),
    Definition(UPDATE, "admin_users", "编辑账号", AccountChange, True),
    Definition(GRANT, "admin_users", "授予管理员身份", AccountChange, True),
    Definition(REVOKE, "admin_users", "撤销管理员身份", AccountChange, True),
    Definition(ENABLE, "admin_users", "启用账号", AccountChange, True),
    Definition(DISABLE, "admin_users", "停用账号", AccountChange, True),
    Definition(CHANGE_PASSWORD, "admin_users", "修改本人密码", record_failure=True),
    Definition(
        INSTITUTION_CREATE, "medical_institutions", "新增医疗机构", InstitutionSnapshot, True
    ),
    Definition(
        INSTITUTION_UPDATE, "medical_institutions", "编辑医疗机构", InstitutionSnapshot, True
    ),
    Definition(
        INSTITUTION_ENABLE, "medical_institutions", "启用医疗机构", InstitutionSnapshot, True
    ),
    Definition(
        INSTITUTION_DISABLE, "medical_institutions", "停用医疗机构", InstitutionSnapshot, True
    ),
    Definition(ODS_CREATE_BATCH, "ods", "创建导入批次", record_failure=True),
    Definition(ODS_RESCAN_FILE, "ods", "重新扫描原件", record_failure=True),
    Definition(ODS_RETRY_FAILED_ROWS, "ods", "重试失败行", record_failure=True),
    Definition(ODS_VOID_FILE, "ods", "作废文件", record_failure=True),
    Definition(ODS_VOID_BATCH, "ods", "作废导入批次", record_failure=True),
)


# Stable audit text only. Never interpolate the exception or the original input.
# One atomic request may fail several attempted actions for the same reason.
_COMMON = {
    "COMMON_INTERNAL_ERROR": "服务内部错误",
    "COMMON_VALIDATION_ERROR": "参数校验失败",
    "COMMON_INVALID_PARAMETER": "请求参数无效",
    "AUTH_FORBIDDEN": "无权访问",
    "AUTH_DEPENDENCY_UNAVAILABLE": "认证服务暂不可用",
}
_REGISTER = {CREATE, GRANT, MEMBER}
_EDIT = {UPDATE, GRANT, REVOKE, MEMBER}
_ACCOUNT = _REGISTER | _EDIT | {ENABLE, DISABLE}
# A revocation may share the edit with profile and membership changes. Disabling is separate.
_SELF_RESTRICTION = {DISABLE, REVOKE, UPDATE, MEMBER}
_DIRECTORY = {a for a, d in DEFINITIONS.items() if d.detail_type is DirectoryChange}
_DEPT_EDIT = {"departments.update", "departments.enable", "departments.disable"}
_ROLE_EDIT = {"roles.update", "roles.enable", "roles.disable"}
_INSTITUTION_EDIT = {INSTITUTION_UPDATE, INSTITUTION_ENABLE, INSTITUTION_DISABLE}
_VOID = {ODS_VOID_FILE, ODS_VOID_BATCH}
_REPROCESS = {ODS_RESCAN_FILE, ODS_RETRY_FAILED_ROWS}
_DISEASE_EDIT = {DISEASE_UPDATE, DISEASE_ENABLE, DISEASE_DISABLE}
_SOURCES = {SOURCE_UPDATE, SOURCE_TEST, SOURCE_ENABLE, SOURCE_DISABLE}
_SPECIFIC = {
    "SOURCE_NOT_FOUND": ("数据源不存在", _SOURCES),
    "SOURCE_UNAVAILABLE": ("数据源服务暂不可用", _SOURCES),
    "SOURCE_ADDRESS_INVALID": ("请使用可访问的公网 HTTPS 域名和规范路径", _SOURCES),
    "SOURCE_STATE_UNAVAILABLE": ("测试记录或限频服务不可用", _SOURCES),
    "SOURCE_EGRESS_DISABLED": ("服务端尚未确认出口隔离", _SOURCES),
    "SOURCE_BAD_RESPONSE": ("来源返回无效或过大的响应", {SOURCE_TEST}),
    "SOURCE_TIMEOUT": ("来源请求超时", {SOURCE_UPDATE, SOURCE_TEST}),
    "SOURCE_RATE_LIMITED": ("来源请求过于频繁，请稍后重试", {SOURCE_TEST}),
    "TEST_REQUIRED": ("请先对当前版本重新测试连接", {SOURCE_ENABLE}),
    "TEST_SUPERSEDED": ("已有更新的连接测试，请刷新", {SOURCE_TEST}),
    "DISEASE_NAME_CONFLICT": ("病种名称已存在", {DISEASE_CREATE, DISEASE_UPDATE}),
    "DISEASE_NOT_FOUND": ("病种不存在", _DISEASE_EDIT),
    "DISEASE_UNAVAILABLE": ("病种服务暂不可用", _DISEASE_EDIT | {DISEASE_CREATE}),
    "COMMON_RATE_LIMITED": ("请求过于频繁，请稍后重试", _REGISTER | {CHANGE_PASSWORD}),
    "CAPTCHA_INVALID": ("验证码无效，请刷新后重试", _REGISTER),
    "CURRENT_PASSWORD_INVALID": ("当前密码错误", {CHANGE_PASSWORD}),
    "PASSWORD_UNCHANGED": ("请设置不同的新密码", {CHANGE_PASSWORD}),
    "ACCOUNT_CHANGED": ("账号状态已变化，请重新登录", _REGISTER | _DIRECTORY | {CHANGE_PASSWORD}),
    "ADMIN_USER_NOT_FOUND": ("账号不存在", _ACCOUNT - {CREATE}),
    "LAST_ACTIVE_ADMIN": ("至少保留一名有效管理员", _SELF_RESTRICTION),
    "SELF_ADMIN_CHANGE_FORBIDDEN": ("不能停用自己或撤销自己的管理员身份", _SELF_RESTRICTION),
    "WRITE_CONFLICT": ("并发写入冲突，请刷新后重试", _ACCOUNT | _DIRECTORY),
    "USERNAME_CONFLICT": ("账号资料已被使用", _REGISTER),
    "PHONE_CONFLICT": ("账号资料已被使用", _REGISTER | _EDIT),
    "EMAIL_CONFLICT": ("账号资料已被使用", _REGISTER | _EDIT),
    "INVALID_DEPARTMENT": ("不能分配不存在或停用的部门", _REGISTER | _EDIT),
    "INVALID_ROLE": ("角色不存在、已停用、所属部门停用或不匹配", _REGISTER | _EDIT),
    "VERSION_CONFLICT": (
        "数据已更新，请刷新后重试",
        (_ACCOUNT - {CREATE})
        | (_DIRECTORY - {"departments.create", "roles.create"})
        | _DISEASE_EDIT
        | _SOURCES,
    ),
    "INVALID_PERMISSION": ("权限码重复或不存在", {"roles.create", "roles.update_permissions"}),
    "PERMISSION_REQUIRED": ("缺少前置权限", {"roles.create", "roles.update_permissions"}),
    "DEPARTMENT_NOT_FOUND": ("部门不存在", _DEPT_EDIT | {"departments.delete", "roles.create"}),
    "ROLE_NOT_FOUND": ("角色不存在", _ROLE_EDIT | {"roles.delete", "roles.update_permissions"}),
    "NAME_CONFLICT": (
        "名称已被使用",
        _DEPT_EDIT | _ROLE_EDIT | {"departments.create", "roles.create"},
    ),
    "ROLE_IN_USE": ("角色仍有成员", {"roles.delete"}),
    "DEPARTMENT_IN_USE": ("部门仍有成员或角色", {"departments.delete"}),
    "INSTITUTION_UNAVAILABLE": ("医疗机构服务暂不可用", _INSTITUTION_EDIT | {INSTITUTION_CREATE}),
    "INSTITUTION_NOT_FOUND": ("医疗机构不存在", _INSTITUTION_EDIT),
    "INSTITUTION_CODE_EXHAUSTED": ("机构编码已用尽", {INSTITUTION_CREATE}),
    "INSTITUTION_NAME_CONFLICT": ("医疗机构名称已存在", {INSTITUTION_CREATE, INSTITUTION_UPDATE}),
    "INSTITUTION_DISABLED": ("医疗机构已停用，请先启用", {INSTITUTION_UPDATE}),
    "ODS_NOT_READY": ("原始数据管理接口暂未开放", _VOID | _REPROCESS | {ODS_CREATE_BATCH}),
    "ODS_UNAVAILABLE": ("原始数据服务暂不可用", _VOID | _REPROCESS | {ODS_CREATE_BATCH}),
    "ODS_NOT_FOUND": ("未找到记录", _VOID | _REPROCESS),
    "ODS_IDEMPOTENCY_CONFLICT": ("相同幂等键的请求内容不同", {ODS_CREATE_BATCH}),
    "ODS_FILE_DUPLICATE": ("文件均已存在", {ODS_CREATE_BATCH}),
    "ODS_INVALID_FILE": ("未受理文件，请核对逐项结果", {ODS_CREATE_BATCH}),
    "ODS_INSTITUTION_UNAVAILABLE": ("请选择已启用的医疗机构", {ODS_CREATE_BATCH}),
    "ODS_STORAGE_UNAVAILABLE": ("原件存储暂不可用", {ODS_CREATE_BATCH}),
    "ODS_UPLOAD_TOO_LARGE": ("上传内容超过当前服务限制", {ODS_CREATE_BATCH}),
    "ODS_ALREADY_VOIDED": ("目标已作废，请刷新后查看", _VOID),
    "ODS_ACTIVE_TASK": ("存在等待或运行中的导入任务", _VOID),
    "ODS_RETRY_UNAVAILABLE": ("当前文件无法重试，请刷新并核对任务和原件", {ODS_RETRY_FAILED_ROWS}),
    "ODS_RESCAN_UNAVAILABLE": ("当前文件无法重扫，请刷新并核对任务和原件", {ODS_RESCAN_FILE}),
}


def failure_message(action: str, code: str) -> str | None:
    definition = DEFINITIONS.get(action)
    if not definition or not definition.record_failure:
        return None
    specific = _SPECIFIC.get(code)
    if specific and action in specific[1]:
        return specific[0]
    return _COMMON.get(code)


def parse_details(action: str, success: bool, value: object) -> SafeModel | None:
    """Decode both stored snapshots and wire data. Historical failures can lack a reason."""
    if value is None:
        return None
    if isinstance(value, FailureDetail) or (
        isinstance(value, dict) and ("error_code" in value or "error_message" in value)
    ):
        reason = FailureDetail.model_validate(value)
        if success or failure_message(action, reason.error_code) != reason.error_message:
            raise ValueError("Invalid failure reason")
        return reason
    # Status-only snapshots overlap across modules. Bind to the registered action.
    definition = DEFINITIONS.get(action)
    if not definition or not definition.detail_type:
        raise ValueError("Unexpected operation details")
    return definition.detail_type.model_validate(value)


class Event(SafeModel):
    event_id: UUID
    operator_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    operator_name: str = Field(min_length=1, max_length=50)
    ip_address: IPvAnyAddress | None
    action: str
    success: StrictBool
    details: (
        CreatedAdmin
        | AccountChange
        | InstitutionSnapshot
        | DiseaseChange
        | SourceChange
        | DirectoryChange
        | MembershipChange
        | FailureDetail
        | None
    )
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    created_at: AwareDatetime

    @field_validator("details", mode="before")
    @classmethod
    def validate_details(cls, value: object, info: ValidationInfo) -> object:
        return parse_details(info.data.get("action", ""), info.data.get("success", True), value)

    @model_validator(mode="after")
    def check_contract(self) -> Self:
        definition = DEFINITIONS.get(self.action)
        if not definition or (not self.success and not definition.record_failure):
            raise ValueError("Operation not enabled")
        if isinstance(self.details, FailureDetail):
            return self
        if definition.detail_type is SourceChange:
            if not self.success or not isinstance(self.details, SourceChange):
                raise ValueError("Missing source snapshot or failure")
            source = self.details
            if source.after_version != source.before_version + int(self.action != SOURCE_TEST):
                raise ValueError("Invalid source version")
            if self.action in (SOURCE_ENABLE, SOURCE_DISABLE) and (
                source.before_enabled == source.after_enabled
                or source.after_enabled != (self.action == SOURCE_ENABLE)
            ):
                raise ValueError("Invalid source transition")
            if source.api_changed and (self.action != SOURCE_UPDATE or source.after_enabled):
                raise ValueError("Changed target must be disabled")
        if definition.detail_type is DiseaseChange:
            if not self.success or not isinstance(self.details, DiseaseChange):
                raise ValueError("Missing disease change or failure reason")
            change = self.details
            if (self.action == DISEASE_CREATE) != (change.before_enabled is None):
                raise ValueError("Invalid disease creation snapshot")
            if self.action in (DISEASE_ENABLE, DISEASE_DISABLE) and (
                change.after_enabled != (self.action == DISEASE_ENABLE)
                or change.before_enabled == change.after_enabled
            ):
                raise ValueError("Invalid disease status snapshot")
        # Only the original management actions had failure messages before reasons existed.
        if not self.success and definition.detail_type in (None, InstitutionSnapshot):
            raise ValueError("Missing failure reason")
        if not self.success and definition.detail_type is DirectoryChange and self.details is None:
            return self
        if not self.success and self.action in (CREATE, MEMBER, GRANT) and self.details is None:
            return self
        if not self.success and self.action == CREATE:
            raise ValueError("Failed creation has no account")
        if isinstance(self.details, AccountChange):
            fields = self.details.model_dump(exclude_none=True)
            fields.pop("id")
            if self.action == UPDATE:
                if set(fields) != {"changed_fields"} or not self.details.changed_fields:
                    raise ValueError("Invalid field changes")
            elif self.action in (GRANT, REVOKE):
                if fields != {"is_admin": self.action == GRANT}:
                    raise ValueError("Invalid administrator change")
            elif fields != {"status": int(self.action == ENABLE)}:
                raise ValueError("Invalid status change")
        if definition.detail_type is None:
            if self.details is not None:
                raise ValueError("Unexpected operation details")
        elif not isinstance(self.details, definition.detail_type):
            raise ValueError("Invalid operation details")
        return self
