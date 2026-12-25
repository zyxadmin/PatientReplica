from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.modules.literature.schema import StoredTime

SourceName = Annotated[
    str,
    StringConstraints(
        strict=True, strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\p{C}]+$"
    ),
]
Endpoint = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=1024,
        description="公网 HTTPS 地址，只支持 443 端口及无参数的规范路径",
    ),
]
Seconds = Annotated[int, Field(strict=True, ge=3, le=20)]
Rate = Annotated[int, Field(strict=True, ge=1, le=1, description="当前每秒仅允许 1 次请求")]
Remark = Annotated[str, Field(strict=True, max_length=500)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class SourceConfig(Input):
    name: SourceName
    website: Endpoint
    api_base_url: Endpoint
    timeout_seconds: Seconds
    requests_per_second: Rate
    remark: Remark


class ConfigChanges(Input):
    name: SourceName | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    website: Endpoint | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    api_base_url: Endpoint | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    timeout_seconds: Seconds | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    requests_per_second: Rate | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    remark: Remark | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def changed(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Supply at least one non-null setting")
        return self


class SourceVersion(Input):
    version: int = Field(strict=True, ge=1, le=2147483647, examples=[1])


class SourceEdit(SourceVersion):
    config: ConfigChanges = Field(examples=[{"name": "示例来源", "timeout_seconds": 10}])


class SourceStatus(SourceVersion):
    enabled: StrictBool


class ConnectionResult(Input):
    success: StrictBool
    elapsed_ms: int = Field(ge=0, strict=True)
    tested_at: datetime
    expires_at: datetime | None


class SourceDetail(BaseModel):
    id: str
    source_type: Literal["europe_pmc"]
    enabled: bool
    version: int
    updated_by: str | None
    created_at: StoredTime
    updated_at: StoredTime
    config: SourceConfig
    last_test: ConnectionResult | None = Field(
        description="当前版本与目标最近完成的一次测试，缺失时不能启用"
    )
    test_state: Literal["unavailable", "untested", "pending", "success", "failed"]


class Sources(BaseModel):
    items: list[SourceDetail]
