from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.core.security import validate_new_password
from app.modules.admin_users import identity


def _check_id(value: str) -> str:
    if int(value) > 2**63 - 1:
        raise ValueError("Invalid administrator ID")
    return value


AdminId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$"), AfterValidator(_check_id)]


class Membership(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department_id: AdminId
    role_ids: list[AdminId]

    @model_validator(mode="after")
    def distinct_roles(self) -> Self:
        if len(set(self.role_ids)) != len(self.role_ids):
            raise ValueError("Duplicate role")
        return self


def distinct_departments(items: list[Membership]) -> list[Membership]:
    if len({m.department_id for m in items}) != len(items):
        raise ValueError("Duplicate department")
    return items


Memberships = Annotated[list[Membership], AfterValidator(distinct_departments)]


class Affiliation(BaseModel):
    id: str
    name: str
    status: int


class MembershipDetail(BaseModel):
    department_id: str
    department_name: str
    status: int
    roles: list[Affiliation]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_admin: StrictBool = False
    memberships: Memberships = Field(default_factory=list, description="初始部门和角色，省略为空")
    username: Annotated[str, AfterValidator(identity.normalize_username)] = Field(
        description="去除首尾空白后为 4 至 30 位 ASCII 字母、数字或下划线，按小写存储"
    )
    real_name: Annotated[str, AfterValidator(identity.normalize_real_name)] = Field(
        description="去除首尾空白后 1 至 50 个字符"
    )
    phone: Annotated[str, AfterValidator(identity.normalize_phone)] = Field(
        description="中国大陆 11 位手机号", repr=False
    )
    email: Annotated[str | None, AfterValidator(identity.normalize_email)] = Field(
        None, description="留空等同未填写，非空时按规范化地址唯一", repr=False
    )
    captcha_id: UUID
    captcha_code: str = Field(pattern=r"^[a-zA-Z0-9]{5}$", repr=False)


class AdminEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 2})
    version: int = Field(strict=True, ge=1, le=4294967295)
    real_name: (
        Annotated[str, AfterValidator(identity.normalize_real_name)] | SkipJsonSchema[None]
    ) = Field(default_factory=lambda: None)
    phone: Annotated[str, AfterValidator(identity.normalize_phone)] | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, repr=False
    )
    email: Annotated[str | None, AfterValidator(identity.normalize_email)] = Field(None, repr=False)
    is_admin: StrictBool | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    memberships: Memberships | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, description="省略保留，空数组清空，提供时完整替换"
    )

    @model_validator(mode="after")
    def require_changes(self) -> Self:
        fields = self.model_fields_set - {"version"}
        if not fields or any(getattr(self, key) is None for key in fields - {"email"}):
            raise ValueError("Supply editable fields. Only email may be cleared.")
        return self


class AdminStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, ge=1, le=4294967295)
    status: int = Field(strict=True, ge=0, le=1)


class CreatedUser(BaseModel):
    id: str
    username: str
    initial_password: str = Field(min_length=20, max_length=20, repr=False)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(
        min_length=8,
        max_length=128,
        description="ASCII 大写、小写、数字、标点至少三类，不含控制字符，须与当前密码不同",
    )

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: SecretStr) -> SecretStr:
        validate_new_password(value.get_secret_value())
        return value


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    page: int = Field(1, ge=1)
    page_size: int = Field(10, ge=1, le=20)
    status: int | None = Field(None, ge=0, le=1, description="0 禁用，1 启用，省略时不限状态")


class OptionQuery(PageQuery):
    keyword: str | None = Field(None, min_length=1, max_length=50, description="用户名或姓名包含")


class AdminQuery(PageQuery):
    department_id: AdminId | None = None
    role_id: AdminId | None = None
    is_admin: bool | None = None
    username: str | None = Field(
        None, min_length=1, max_length=50, description="用户名包含，忽略大小写"
    )
    real_name: str | None = Field(None, min_length=1, max_length=50, description="姓名包含")
    phone: Annotated[str, AfterValidator(identity.normalize_phone)] | None = Field(
        None, description="完整手机号", repr=False
    )
    email: Annotated[str, Field(min_length=1), AfterValidator(identity.normalize_email)] | None = (
        Field(None, description="完整邮箱", repr=False)
    )
    created_by: AdminId | None = None
    created_at_start: AwareDatetime | None = Field(None, description="创建时间下限，含，须带时区")
    created_at_end: AwareDatetime | None = Field(None, description="创建时间上限，不含，须带时区")
    sort_by: Literal["created_at", "username"] = "created_at"
    sort_order: Literal["asc", "desc"] = "desc"

    @field_validator("created_at_start", "created_at_end", mode="before")
    @classmethod
    def require_iso_timestamp(cls, value: object) -> object:
        # AwareDatetime also accepts bare Unix timestamps, which have no explicit offset.
        if isinstance(value, str) and value[10:11] not in ("T", "t"):
            raise ValueError("Expected an ISO 8601 timestamp with a time zone")
        return value

    @field_validator("created_at_start", "created_at_end")
    @classmethod
    def validate_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            utc = value.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError("Invalid UTC timestamp") from exc
        if utc.year < 1000:
            raise ValueError("Timestamp outside MySQL DATETIME range")
        return utc

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if (
            self.created_at_start
            and self.created_at_end
            and self.created_at_start >= self.created_at_end
        ):
            raise ValueError("Invalid creation interval")
        return self


class AdminOption(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)

    id: str
    username: str
    real_name: str


# MySQL DATETIME columns in admin_users store UTC without a zone.
StoredTime = Annotated[datetime, AfterValidator(lambda value: value.replace(tzinfo=UTC))]


class AdminProfile(AdminOption):
    phone: str = Field(repr=False)
    email: str | None = Field(repr=False)
    status: int
    created_at: StoredTime
    password_updated_at: StoredTime


class AdminDepartment(Affiliation):
    roles: list[Affiliation]


class _AdminFields(AdminOption):
    is_admin: bool
    version: int
    phone: str = Field(repr=False)
    email: str | None = Field(repr=False)
    status: int
    created_by: str | None
    created_by_name: str | None
    created_at: StoredTime


class AdminRow(_AdminFields):
    departments: list[AdminDepartment]


class AdminDetail(_AdminFields):
    departments: list[Affiliation]
    memberships: list[MembershipDetail]
    updated_at: StoredTime
    password_updated_at: StoredTime


class AdminPage[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
