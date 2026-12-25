from datetime import datetime
from typing import Annotated, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.literature.schema import DiseaseAliases, DiseaseId, Keywords, MedicalTerm

Language = Literal["eng"]
Source = Literal["MED"]
PublicationType = Literal["Systematic Review", "Meta-Analysis", "Practice Guideline", "Guideline"]
Version = Annotated[int, Field(ge=1, le=2147483647)]
Year = Annotated[int, Field(ge=1000, le=9999)]


class Conditions(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    source_id: DiseaseId
    source_version: Version
    disease_id: DiseaseId | None = None
    disease_version: Version | None = None
    year_from: Year | None = None
    year_to: Year | None = None
    languages: list[Language] = Field(default_factory=list)
    publication_types: list[PublicationType] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    licenses: list[str] = Field(
        default_factory=list, max_length=0, description="尚未核实精确匹配，当前请省略许可条件"
    )
    open_access: bool = True
    in_epmc: bool = True

    @model_validator(mode="after")
    def paired(self) -> Self:
        if (self.disease_id is None) != (self.disease_version is None):
            raise ValueError("Incomplete disease version")
        if (self.year_from is None) != (self.year_to is None) or (
            self.year_from and self.year_to and self.year_from > self.year_to
        ):
            raise ValueError("Invalid year range")
        return self


class PageConditions(Conditions):
    page_size: int = Field(20, json_schema_extra={"enum": [20, 50, 100]})

    @model_validator(mode="after")
    def size(self) -> Self:
        if self.page_size not in (20, 50, 100):
            raise ValueError("Invalid page size")
        return self


class Phrases(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    temporary_terms: list[MedicalTerm] = Field(default_factory=list, min_length=1, max_length=5)
    extra_terms: list[MedicalTerm] = Field(default_factory=list, min_length=1, max_length=5)


class Capabilities(BaseModel):
    languages: list[str] = list(get_args(Language))
    sources: list[str] = list(get_args(Source))
    publication_types: list[str] = list(get_args(PublicationType))
    licenses: list[str] = []
    page_sizes: list[int] = [20, 50, 100]


class PublicSource(BaseModel):
    id: str
    version: int
    name: str
    host: str
    is_default: bool
    capabilities: Capabilities


class PublicDisease(BaseModel):
    model_config = ConfigDict(from_attributes=True, coerce_numbers_to_str=True)
    id: DiseaseId
    version: int
    name_zh: str
    name_en: str | None
    aliases: DiseaseAliases
    keywords: Keywords


class SearchOptions(BaseModel):
    sources: list[PublicSource]
    diseases: list[PublicDisease]


class SearchCount(BaseModel):
    source_id: str
    source_version: int
    disease_id: str | None
    disease_version: int | None
    host: str
    hit_count: int
    queried_at: datetime
    effective_query: str


class Article(BaseModel):
    source_id: str
    source_version: int
    host: str
    platform: Literal["europe_pmc"] = "europe_pmc"
    source: str | None
    id: str | None
    pmid: str | None
    pmcid: str | None
    doi: str | None
    title: str | None
    authors: str | None
    journal: str | None
    publisher: str | None
    publication_date: str | None
    date_precision: Literal["day", "month", "year", "unknown"]
    language: str | None
    publication_types: list[str]
    abstract: str | None
    open_access: bool | None
    in_epmc: bool | None
    license: str | None
    license_verified: Literal[False] = False
    retraction_status: Literal["not_marked", "unknown"]
    landing_url: str | None
    missing_identifier: bool


class SearchPage(SearchCount):
    items: list[Article]
    page_size: int
    next_cursor: str | None
    cursor_fingerprint: str | None
    cursor_repeated: bool
