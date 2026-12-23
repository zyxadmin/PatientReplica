"""ODS wire models. Excel coordinates are one-based, upload result indexes zero-based."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.common.responses import ErrorResponse
from app.modules.medical_institutions.schema import InstitutionId, Name


def _check_id(value: str) -> str:
    if int(value) >= 2**64:
        raise ValueError("Invalid ODS ID")
    return value


OdsId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$"), AfterValidator(_check_id)]
Count = Annotated[int, Field(ge=0)]
Position = Annotated[int, Field(ge=1)]
BatchName = Annotated[str, Field(min_length=1, max_length=128)]
_STATUS = "0 等待中，1 处理中，2 成功，3 部分成功，4 失败，5 无数据"
BatchStatus = Annotated[Literal[0, 1, 2, 3, 4, 5, 6], Field(description=_STATUS + "，6 全部作废")]
ProcessingStatus = Annotated[Literal[0, 1, 2, 3, 4, 5], Field(description=_STATUS)]
Level = Annotated[Literal[1, 2, 3], Field(description="1 文件，2 工作表，3 行")]
Severity = Annotated[Literal[1, 2], Field(description="1 阻断错误，2 质量提示，不计入失败行数")]
Resolution = Annotated[Literal[0, 1], Field(description="0 未解决，1 已解决")]


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class InstitutionOptionQuery(PageQuery):
    purpose: Literal["upload", "filter"]
    institution_name: Name | None = None


class OdsInstitutionOption(BaseModel):
    id: InstitutionId
    institution_name: str


class BatchQuery(PageQuery):
    batch_no: str | None = Field(None, min_length=1, max_length=40)
    batch_name: BatchName | None = None
    institution_id: InstitutionId | None = None
    status: BatchStatus | None = None
    data_start_date: date | None = Field(None, description="与声明覆盖范围相交，含起日")
    data_end_date: date | None = Field(None, description="含止日")
    created_at_start: AwareDatetime | None = Field(None, description="上传时间起点，含，带时区")
    created_at_end: AwareDatetime | None = Field(None, description="上传时间终点，不含，带时区")

    @field_validator("status", mode="before")
    @classmethod
    def parse_status(cls, value: object) -> object:
        return _query_code(value)

    @field_validator("data_start_date", "data_end_date", mode="before")
    @classmethod
    def date_only(cls, value: object) -> object:
        if isinstance(value, str) and (len(value) != 10 or value[4:5] != "-" or value[7:8] != "-"):
            raise ValueError("Expected YYYY-MM-DD")
        if isinstance(value, str) and value[:4] < "1000":
            raise ValueError("Date outside the storage range")
        return value

    @field_validator("created_at_start", "created_at_end", mode="before")
    @classmethod
    def iso_time(cls, value: object) -> object:
        if isinstance(value, str) and value[10:11] not in {"T", "t"}:
            raise ValueError("Expected an ISO timestamp")
        return value

    @field_validator("created_at_start", "created_at_end")
    @classmethod
    def utc_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            instant = value.astimezone(UTC)
        except OverflowError:
            raise ValueError("UTC conversion overflow") from None
        if instant.year < 1000:
            raise ValueError("Timestamp outside the storage range")
        return instant

    @model_validator(mode="after")
    def ranges(self) -> Self:
        if (
            self.data_start_date
            and self.data_end_date
            and self.data_start_date > self.data_end_date
        ):
            raise ValueError("Invalid data range")
        if (
            self.created_at_start
            and self.created_at_end
            and self.created_at_start >= self.created_at_end
        ):
            raise ValueError("Invalid upload range")
        return self


def _query_code(value: object) -> object:
    if isinstance(value, str) and len(value) == 1 and value in "0123456":
        return int(value)
    return value


class ImportErrorQuery(PageQuery):
    batch_id: OdsId | None = None
    file_id: OdsId | None = None
    sheet_id: OdsId | None = None
    task_id: OdsId | None = None
    error_level: Level | None = None
    severity: Severity | None = None
    error_code: str | None = Field(None, min_length=1, max_length=64)
    status: Resolution | None = None

    @field_validator("error_level", "severity", "status", mode="before")
    @classmethod
    def parse_code(cls, value: object) -> object:
        return _query_code(value)


class OdsPage[T](BaseModel):
    items: list[T]
    total: Count
    page: Position
    page_size: int = Field(ge=1, le=100)


class OdsVoid(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    void_reason: str = Field(min_length=1, max_length=255, repr=False)


class UploadMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institution_id: InstitutionId
    batch_name: BatchName | None = None
    data_start_date: date | None = None
    data_end_date: date | None = None
    remark: str | None = Field(None, max_length=255)

    @field_validator("data_start_date", "data_end_date", mode="before")
    @classmethod
    def date_only(cls, value: object) -> object:
        return BatchQuery.date_only(value)

    @model_validator(mode="after")
    def ranges(self) -> Self:
        if (
            self.data_start_date
            and self.data_end_date
            and self.data_start_date > self.data_end_date
        ):
            raise ValueError("Invalid data range")
        return self


class UploadForm(UploadMetadata):
    """每次上传包含一个启用机构和一份或多份整理后的 Excel，选填项为空时省略。"""

    files: list[bytes] = Field(
        min_length=1, description="仅支持 .xlsx 文件，多文件请重复提交 files 字段"
    )


class AcceptedFile(BaseModel):
    index: Count
    result: Literal["ACCEPTED"]
    file_id: OdsId
    task_id: OdsId


class DuplicateFile(BaseModel):
    index: Count
    result: Literal["DUPLICATE"]
    existing_batch_id: OdsId
    existing_file_id: OdsId


class RejectedFile(BaseModel):
    index: Count
    result: Literal["REJECTED"]
    reason_code: str


class UploadReceipt(BaseModel):
    batch_id: OdsId
    batch_no: str
    accepted_count: Count = Field(description="成功受理的文件数，202 响应至少有一份")
    duplicate_count: Count
    rejected_count: Count
    files: list[
        Annotated[AcceptedFile | DuplicateFile | RejectedFile, Field(discriminator="result")]
    ] = Field(min_length=1, description="按提交顺序逐项返回，index 从 0 开始")


class UploadConflict(ErrorResponse):
    files: list[DuplicateFile] | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, description="全部重复时返回，其他冲突省略"
    )


class UploadInvalid(ErrorResponse):
    files: (
        list[Annotated[DuplicateFile | RejectedFile, Field(discriminator="result")]]
        | SkipJsonSchema[None]
    ) = Field(default_factory=lambda: None, description="无受理且含无效文件时返回，参数错误省略")


class RowCounts(BaseModel):
    total_rows: Count = Field(description="已识别行数，扫描结束前可能不完整")
    success_rows: Count
    failed_rows: Count = Field(description="未解决的失败行位置数，不包含质量提示")


class OdsSummary(RowCounts):
    institution_count: Count
    batch_count: Count
    file_count: Count
    business_sheet_count: Count
    warning_count: Count
    running_task_count: Count
    waiting_task_count: Count
    updated_at: AwareDatetime


class BatchRow(RowCounts):
    id: OdsId
    batch_no: str
    batch_name: str | None = Field(description="仅有概况权限时为空")
    institution_id: InstitutionId
    institution_name: str
    data_start_date: date | None
    data_end_date: date | None
    file_count: Count = Field(description="未作废的文件数量")
    status: BatchStatus
    created_at: AwareDatetime


class BatchDetail(BatchRow):
    remark: str | None
    created_by: str
    updated_at: AwareDatetime


class FileRow(RowCounts):
    id: OdsId
    batch_id: OdsId
    file_name: str = Field(description="仅有概况权限时以文件 ID 代替原名")
    file_type: Literal["XLSX", "XLS"]
    file_size: Count = Field(description="文件字节数")
    sheet_count: Count
    status: ProcessingStatus
    scan_complete: bool
    voided_at: AwareDatetime | None = Field(description="空值为有效文件，作废保留原处理状态")
    created_at: AwareDatetime


type ReimportAction = Literal["RETRY_FAILED_ROWS", "RESCAN"]
type BlockReason = Literal[
    "ACTIVE_TASK",
    "VOIDED",
    "NO_ACTION",
    "STRUCTURE_ERROR",
    "ORIGINAL_INVALID",
    "RESOURCE_LIMIT",
    "CONTENT_CONFLICT",
    "NOT_READY",
]


class PatientSheet(BaseModel):
    sheet_id: OdsId
    sheet_no: Position
    sheet_name: str
    data_domain: str | None
    queryable: bool
    matched_count: Count | None = Field(description="不可查询时为 null，可查询但未匹配为 0")
    reason: str | None = Field(description="不可查询的原因")
    first_cursor: str | None = Field(description="有匹配时用于明细第一页，重新统计后替换")


class PatientDomain(BaseModel):
    data_domain: str
    matched_count: Count = Field(description="本域可查询工作表的已匹配行数之和")
    complete: bool


class PatientTrace(BaseModel):
    matched_total: Count = Field(description="只计当前文件已保存且匹配的业务行，不去重")
    complete: bool = Field(description="为 false 时，仅代表当前可查询部分")
    warnings: list[str]
    sheets: list[PatientSheet] = Field(description="按原表顺序，含零匹配和不可查询的业务表")
    domains: list[PatientDomain] = Field(description="按已知域首次出现顺序汇总")


class FileDetail(FileRow):
    patient_trace: PatientTrace | None = Field(
        None, exclude_if=lambda v: v is None, description="仅在文件详情提供患者编号头时返回"
    )
    latest_task_id: OdsId | None = Field(None, description="最新任务 ID，重新导入时用作前序条件")
    recommended_action: ReimportAction | None = Field(
        None, description="重试未解决的业务行或重新扫描原件"
    )
    action_block_reason: BlockReason | None = Field(None, description="当前无法重新导入的原因")
    institution_id: InstitutionId
    file_hash: str = Field(pattern="^[0-9a-f]{64}$", description="上传原件的 SHA-256")
    uploaded_by: str
    voided_by: str | None
    void_reason: str | None
    updated_at: AwareDatetime


class SheetRow(RowCounts):
    id: OdsId
    file_id: OdsId
    sheet_no: Position
    sheet_name: str = Field(description="仅有概况权限时以序号代替原名")
    sheet_type: Literal["BUSINESS", "DICTIONARY", "UNKNOWN"]
    data_domain: str | None = Field(description="完整数据域名，字典或未确定时为空")
    status: ProcessingStatus
    scan_complete: bool


class SheetDetail(SheetRow):
    header_row: Position | None
    header_end_row: Position | None
    data_start_row: Position | None
    headers: list[list[str | None]] | None
    header_merges: list[str] | None


class DictionaryEntry(BaseModel):
    row_no: Position
    sequence: str | None = Field(description="字典原序号")
    sheet_name: str | None
    data_domain: str | None
    column_no: Position | None
    category: str | None
    field_name: str | None
    priority: str | None
    data_type: str | None
    unit: str | None
    remark: str | None


class OdsColumn(BaseModel):
    column_no: Position
    category: str | None
    field_name: str | None
    dictionary_row_no: Position | None = Field(None, description="匹配到的字段字典原行号")


class RawRow(BaseModel):
    id: OdsId
    row_no: Position
    raw_data: list[str | None] = Field(
        repr=False, description="与 columns 同序，空值和空字符串不同"
    )


class RecordPage(BaseModel):
    sheet_id: OdsId
    sheet_name: str
    data_domain: str | None
    headers: list[list[str | None]] = Field(description="完整原始表头，合并区域从属位置保留 null")
    header_merges: list[str] = Field(description="原表完整合并坐标，选列时不重排")
    columns: list[OdsColumn] = Field(description="按原表列号升序排列，列号从 1 开始")
    items: list[RawRow]
    next_cursor: str | None = Field(description="空值代表结束，记录集合改变后重新查询")


class ImportTask(BaseModel):
    id: OdsId
    file_id: OdsId
    parent_task_id: OdsId | None
    task_type: Literal[0, 1, 2] = Field(description="0 首次导入，1 失败行重试，2 整文件重扫")
    retry_count: Count
    status: ProcessingStatus
    scan_complete: bool
    total_rows: Count | None = Field(description="本任务的目标行数，未知时为空")
    processed_rows: Count
    success_rows: Count
    failed_rows: Count
    progress_percent: float | None = Field(ge=0, le=100, description="总量未知时为空")
    current_sheet_name: str | None
    next_dispatch_at: AwareDatetime | None = Field(
        default=None, description="等待任务的下一次投递或检查时间，未纳管或已离开等待时为空"
    )
    dispatch_error_code: Literal["DISPATCH_EXHAUSTED", "WAITING_TIMEOUT"] | None = Field(
        default=None, description="未领取即终止的原因，分别为投递次数耗尽、等待超时，其他情况为空"
    )
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    created_at: AwareDatetime


class ImportIssue(BaseModel):
    id: OdsId
    batch_id: OdsId
    file_id: OdsId
    task_id: OdsId
    sheet_id: OdsId | None
    sheet_name: str | None
    row_no: Position | None
    column_no: Position | None
    error_level: Level
    severity: Severity
    error_stage: Literal["READ", "HEADER", "PARSE", "WRITE"]
    error_code: str
    error_message: str
    status: Resolution
    retryable: bool
    created_at: AwareDatetime


class IssueDetail(ImportIssue):
    cell_address: str | None
    resolved_at: AwareDatetime | None
    resolved_task_id: OdsId | None
