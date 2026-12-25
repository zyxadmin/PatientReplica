import re
import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema


def _normalize(value: object) -> str:
    if not isinstance(value, str) or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("Invalid text")
    return " ".join(unicodedata.normalize("NFKC", value).split())


_PRIVATE_OR_NARRATIVE = re.compile(
    r"病[历案人]|(?:门诊|住院|就诊|医保卡|诊疗卡|患者|健康卡)(?:编?号|编码|ID)"
    r"|身份证|患[者儿]|姓名|手机号|主诉|现病史|自述|\d+岁|入院[一二三四五六七八九十\d]+天"
    r"|\b(?:MRN|patient[ -]?ID|medical[ -]?record[ -]?(?:no|number|id))(?=\b|\d|[a-z]+\d)"
    r"|\b(?:patient|case|(?:medical[ -]?)?record|hospital|chart|admission)[ -]?"
    r"(?:identifier|id|number|no)(?:\b|\d)"
    r"|\b(?:phone|tel|mobile)[ -]?\d"
    r"|\bpatient (?:reports|presents|has|was|is)\b|\d+[ -]year[ -]old\b"
    r"|\bdiagnosed with .+ (?:yesterday|today|last week)\b",
    re.IGNORECASE,
)


def _term(value: str) -> str:
    # A short public term, never a raw search expression or patient narrative.
    if (
        not any(c.isalpha() for c in value)
        or any(not (c.isalnum() or c in " -+'") for c in value)
        or sum(c.isdigit() for c in value) >= 7
        or len(value.split()) > 10
        or re.search(r"\b(?:AND|OR|NOT|NEAR|PROX)\b", value, re.I)
        or _PRIVATE_OR_NARRATIVE.search(value)
    ):
        raise ValueError("Only public medical terms are permitted")
    return value


def _distinct(values: list[str]) -> list[str]:
    unique: dict[str, str] = {}
    for value in values:
        unique.setdefault(value.casefold(), value)
    return list(unique.values())


def _id(value: str) -> str:
    if int(value) >= 2**63:
        raise ValueError("Identifier out of range")
    return value


DiseaseId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$"), AfterValidator(_id)]
ChineseName = Annotated[str, Field(min_length=1, max_length=100), BeforeValidator(_normalize)]
EnglishName = Annotated[str, Field(min_length=1, max_length=255), BeforeValidator(_normalize)]
ShortName = Annotated[str, Field(min_length=1, max_length=80), BeforeValidator(_normalize)]
MedicalTerm = Annotated[ShortName, AfterValidator(_term)]
Keywords = Annotated[
    list[MedicalTerm], Field(min_length=1, max_length=20), AfterValidator(_distinct)
]
Names = Annotated[list[ShortName], Field(max_length=20), AfterValidator(_distinct)]
StoredTime = Annotated[datetime, AfterValidator(lambda value: value.replace(tzinfo=UTC))]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class DiseaseAliases(_Input):
    zh: Names = Field(default_factory=list)
    en: Names = Field(default_factory=list)


class DiseaseCreate(_Input):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"name_zh": "示例疾病", "keywords": ["sample disease"], "enabled": True}]
        }
    )
    name_zh: ChineseName
    name_en: EnglishName | None = None
    aliases: DiseaseAliases = Field(default_factory=DiseaseAliases)
    keywords: Keywords = Field(description="用于标题和摘要检索的公开医学短语，至少一个")
    enabled: StrictBool = True


class DiseasePatch(_Input):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"version": 1, "aliases": {"zh": ["示例简称"]}},
                {"version": 2, "enabled": False},
            ]
        }
    )
    version: int = Field(strict=True, ge=1, le=2147483647)
    name_zh: ChineseName | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    name_en: EnglishName | None = None
    aliases: DiseaseAliases | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    keywords: Keywords | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    enabled: StrictBool | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        updates = self.model_fields_set - {"version"}
        if not updates or any(getattr(self, k) is None for k in updates - {"name_en"}):
            raise ValueError("Missing change or required value")
        return self


class DiseaseQuery(_Input):
    page: int = Field(default=1, ge=1, le=2**31 - 1)
    page_size: int = Field(default=20, ge=1, le=100)


class DiseaseDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True, coerce_numbers_to_str=True)
    id: DiseaseId
    name_zh: str
    name_en: str | None
    aliases: DiseaseAliases
    keywords: list[str]
    enabled: bool
    version: int
    updated_by: str | None
    created_at: StoredTime
    updated_at: StoredTime


class DiseasePage(BaseModel):
    items: list[DiseaseDetail]
    page: int
    page_size: int
    total: int
