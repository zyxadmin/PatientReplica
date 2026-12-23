from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.modules.admin_users.schema import AdminId, StoredTime

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, Field(max_length=500)]
Status = Annotated[int, Field(strict=True, ge=0, le=1)]
Version = Annotated[int, Field(strict=True, ge=1, le=4294967295)]
Codes = list[Annotated[str, Field(min_length=1, max_length=100)]]


class DepartmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {"name": "示例部门"}})
    name: Name
    description: Description | None = None
    status: Status = 1


class RoleCreate(DepartmentCreate):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {"name": "示例角色", "department_id": "1", "permission_codes": ["ods.view"]}
        }
    )
    department_id: AdminId
    permission_codes: Codes = Field(default_factory=list)


class DirectoryEdit(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"minProperties": 2, "example": {"version": 1, "status": 0}},
    )
    version: Version
    name: Name | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    description: Description | None = None
    status: Status | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def validate_edit(self) -> Self:
        fields = self.model_fields_set - {"version"}
        if not fields or any(getattr(self, k) is None for k in fields - {"description"}):
            raise ValueError("Supply changes. Only description may be null.")
        return self


class PermissionEdit(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {"version": 1, "permission_codes": ["ods.view", "ods.upload"]}
        },
    )
    version: Version
    permission_codes: Codes


class DirectoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)
    status: int | None = Field(None, ge=0, le=1)


class RoleQuery(DirectoryQuery):
    department_id: AdminId | None = None


class DepartmentRow(BaseModel):
    model_config = ConfigDict(from_attributes=True, coerce_numbers_to_str=True)
    id: str
    name: str
    description: str | None
    status: int
    version: int
    created_at: StoredTime
    updated_at: StoredTime


class RoleRow(DepartmentRow):
    department_id: str


class DepartmentDetail(DepartmentRow):
    member_count: int
    role_count: int


class RoleDetail(RoleRow):
    permission_codes: list[str]
    invalid_permission_codes: list[str] = Field(description="已失效，下一次保存完整权限集合时清理")


class PermissionLeaf(BaseModel):
    code: str
    name: str
    requires: list[str]


class PermissionGroup(BaseModel):
    key: str
    name: str
    children: list[PermissionLeaf]


class PermissionMenu(BaseModel):
    key: str
    name: str
    children: list[PermissionGroup]
