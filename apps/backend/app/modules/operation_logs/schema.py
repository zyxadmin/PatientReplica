from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.modules.operation_logs.events import (
    DEFINITIONS,
    MODULES,
    AccountChange,
    CreatedAdmin,
    DirectoryChange,
    DiseaseChange,
    FailureDetail,
    InstitutionSnapshot,
    MembershipChange,
    SourceChange,
)


def _identifier(value: str) -> str:
    if int(value) > 2**63 - 1:
        raise ValueError("ID out of range")
    return value


LogId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$"), AfterValidator(_identifier)]


class _Pagination(BaseModel):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)


class LogFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    snapshot_id: LogId | None = Field(None, description="翻页传首次返回的入库 ID 上限，刷新时省略")
    operator_id: LogId | None = None
    module: str | None = None
    action: str | None = None
    success: bool | None = None
    created_at_start: AwareDatetime | None = Field(None, description="含起点，须带时区")
    created_at_end: AwareDatetime | None = Field(None, description="不含终点，须带时区")

    @field_validator("created_at_start", "created_at_end", mode="before")
    @classmethod
    def iso_only(cls, value: object) -> object:
        if isinstance(value, str) and value[10:11] not in {"T", "t"}:
            raise ValueError("Expected ISO timestamp")
        return value

    @field_validator("created_at_start", "created_at_end")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            result = value.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError("Invalid time") from exc
        if result.year < 1000:
            raise ValueError("Time outside MySQL range")
        return result

    @model_validator(mode="after")
    def validate_filters(self) -> Self:
        if self.action is not None and self.action not in DEFINITIONS:
            raise ValueError("Unknown action")
        if self.module is not None and self.module not in MODULES:
            raise ValueError("Unknown module")
        if (
            self.created_at_start
            and self.created_at_end
            and self.created_at_start >= self.created_at_end
        ):
            raise ValueError("Invalid time range")
        return self


class LogQuery(LogFilters, _Pagination):
    pass


class OperationDefinition(BaseModel):
    module: str
    module_name: str
    action: str
    name: str


StoredTime = Annotated[datetime, AfterValidator(lambda value: value.replace(tzinfo=UTC))]


class LogRow(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)
    id: str
    operator_id: str
    operator_name: str
    ip_address: str | None
    module: str
    action: str
    success: bool
    created_at: StoredTime


class LogDetail(LogRow):
    request_id: str
    details: CreatedAdmin | FailureDetail | None = Field(
        description="开户成功快照或失败原因。历史失败可能为空。"
    )
    account: AccountChange | None = None
    membership: MembershipChange | None = None
    directory: DirectoryChange | None = None
    disease: DiseaseChange | None = None
    source: SourceChange | None = None
    institution: InstitutionSnapshot | None = Field(None, description="机构操作提交时的身份与名称")


class LogPage(BaseModel):
    items: list[LogRow]
    total: int
    page: int
    page_size: int
    snapshot_id: str | None = Field(description="本次筛选的最高可见 ID，空结果为 null")


class ModuleCount(BaseModel):
    module: str
    module_name: str
    count: int = Field(ge=1, description="筛选范围内该模块的操作次数")


class RecentOperator(BaseModel):
    operator_id: str
    operator_name: str = Field(description="该账号在筛选范围内最近一次操作时的姓名")
    last_operated_at: StoredTime = Field(description="最近一次操作发生时间（UTC）")
    count: int = Field(ge=1, description="筛选范围内该账号的操作次数")


class LogSummary(BaseModel):
    total: int = Field(ge=0, description="当前筛选和权限范围内的日志总量")
    success_count: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    top_modules: list[ModuleCount] = Field(
        max_length=5, description="按次数降序，次数相同按模块编码升序"
    )
    recent_operators: list[RecentOperator] = Field(
        max_length=5, description="按账号去重，按最近操作时间和该条日志 ID 倒序"
    )
    snapshot_id: str | None = Field(description="本次筛选的最高可见 ID，空结果为 null")
    updated_at: datetime = Field(description="本次统计生成时间（UTC），与日志发生时间分开")
