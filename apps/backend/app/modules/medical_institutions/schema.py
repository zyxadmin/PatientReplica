import re
from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema


def _check_id(value: str) -> str:
    if int(value) >= 2**64:
        raise ValueError("Invalid institution ID")
    return value


def _number(value: object) -> int:
    if type(value) is not int:
        raise ValueError("An integer is required")
    return value


def _query_number(value: object) -> object:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,2}", value):
        return int(value)
    return value


InstitutionId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$"), AfterValidator(_check_id)]
Code = Annotated[str, Field(pattern=r"^MI[0-9]{6}$")]
Name = Annotated[str, Field(min_length=1, max_length=128)]
Region = Annotated[str, Field(min_length=1, max_length=32)]
Kind = Annotated[Literal[1, 2, 3, 4, 5, 6, 7, 8, 99], BeforeValidator(_number)]
Grade = Annotated[Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10], BeforeValidator(_number)]
Status = Annotated[Literal[0, 1], BeforeValidator(_number)]
StoredTime = Annotated[datetime, AfterValidator(lambda x: x.replace(tzinfo=UTC))]


class InstitutionQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    page: int = Field(1, ge=1, le=2**63 - 1)
    page_size: int = Field(20, ge=1, le=100)
    institution_code: Code | None = None
    institution_name: Name | None = Field(None, description="包含指定文字，% 和 _ 按字面匹配")
    institution_type: Annotated[Kind, BeforeValidator(_query_number)] | None = None
    hospital_grade: Annotated[Grade, BeforeValidator(_query_number)] | None = None
    status: Annotated[Status, BeforeValidator(_query_number)] | None = None
    province: Region | None = None
    city: Region | None = None


class _ProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    hospital_grade: Grade | None = Field(
        None, description="1 至 9 为三级至一级各甲乙丙等，10 未定级，空为未知或不适用"
    )
    province: Region | None = None
    city: Region | None = None
    contact_name: str | None = Field(None, min_length=1, max_length=64, repr=False)
    contact_phone: str | None = Field(
        None,
        min_length=1,
        max_length=32,
        repr=False,
        description="手机号或座机，可含区号与分机，须提供未脱敏号码",
    )
    remark: str | None = Field(None, min_length=1, max_length=255, repr=False)

    @field_validator("contact_phone")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        if value is not None and not (
            re.search("[0-9]", value)
            and re.fullmatch(r"[0-9+()（） .#-]+(?:(?:转|分机|ext\.?|x) *[0-9]+)?", value, re.I)
        ):
            raise ValueError("Invalid phone")
        return value


class InstitutionCreate(_ProfileFields):
    institution_name: Name
    institution_type: Kind = Field(
        description="1 综合医院、2 专科医院、3 中医医院、4 社区卫生服务中心、"
        "5 乡镇卫生院、6 体检中心、7 诊所、8 医学检验机构、99 其他"
    )
    status: Status = 1


class InstitutionUpdate(_ProfileFields):
    # Optional on PATCH, but these two columns cannot be cleared.
    institution_name: Name | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    institution_type: Kind | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        for key in ("institution_name", "institution_type"):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError("Required field cannot be cleared")
        return self


class InstitutionStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status = Field(description="0 停用，1 启用")


class InstitutionCode(BaseModel):
    institution_code: Code


class InstitutionSummary(BaseModel):
    total: int = Field(ge=0, description="机构总数")
    enabled_count: int = Field(ge=0, description="启用机构数")
    disabled_count: int = Field(ge=0, description="停用机构数")


class _InstitutionInfo(InstitutionCode):
    model_config = ConfigDict(from_attributes=True, coerce_numbers_to_str=True)
    id: InstitutionId
    institution_name: str
    institution_type: Kind
    hospital_grade: Grade | None
    province: str | None
    city: str | None
    contact_name: str | None = Field(repr=False)
    status: Status
    created_at: StoredTime
    updated_at: StoredTime


class InstitutionDetail(_InstitutionInfo):
    contact_phone: str | None = Field(repr=False)
    remark: str | None = Field(repr=False)


class InstitutionRow(_InstitutionInfo):
    contact_phone: str | None = Field(description="脱敏电话，禁止用于编辑回填", repr=False)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def mask_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if re.fullmatch(r"1[0-9]{10}", value):
            return value[:3] + "****" + value[-4:]
        landline = re.fullmatch(
            r"(0[0-9]{2,3}-)?[0-9]{3,4}([0-9]{4})(?: *(?:转|分机|ext\.?|x|#) *[0-9]+)?", value, re.I
        )
        if landline:
            return (landline[1] or "") + "****" + landline[2]
        return "****"


class InstitutionPage(BaseModel):
    items: list[InstitutionRow]
    total: int
    page: int
    page_size: int
