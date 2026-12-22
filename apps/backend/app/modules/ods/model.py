"""ODS stores the submitted workbook and coordinates, never inferred clinical events."""

from datetime import date, datetime
from typing import Annotated

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, INTEGER, JSON, TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

_OPTIONS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"}
_Id = Annotated[int, mapped_column(BIGINT(unsigned=True))]
_Count = Annotated[int, mapped_column(BIGINT(unsigned=True), server_default=text("0"))]
_Code = Annotated[int, mapped_column(TINYINT(unsigned=True), server_default=text("0"))]


class _Row:
    id: Mapped[_Id] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)")
    )


class _Counts:
    status: Mapped[_Code]
    total_rows: Mapped[_Count]
    success_rows: Mapped[_Count]
    failed_rows: Mapped[_Count]


class Batch(_Row, _Counts, Base):
    __tablename__ = "raw_import_batch"
    __table_args__ = (
        UniqueConstraint("batch_no", name="uq_raw_batch_no"),
        UniqueConstraint("created_by", "key_hash", name="uq_raw_batch_key"),
        Index("ix_raw_batch_org_created", "institution_id", "created_at"),
        Index("ix_raw_batch_created", "created_at", "id"),
        CheckConstraint("status <= 6", name="ck_raw_batch_status"),
        CheckConstraint("data_start_date <= data_end_date", name="ck_raw_batch_dates"),
        _OPTIONS,
    )
    institution_id: Mapped[_Id] = mapped_column(ForeignKey("medical_institution.id"))
    batch_no: Mapped[str] = mapped_column(String(40))
    batch_name: Mapped[str | None] = mapped_column(String(128))
    created_by: Mapped[_Id]
    data_start_date: Mapped[date | None]
    data_end_date: Mapped[date | None]
    remark: Mapped[str | None] = mapped_column(String(255))
    file_count: Mapped[_Count]
    key_hash: Mapped[str] = mapped_column(CHAR(64))
    request_hash: Mapped[str] = mapped_column(CHAR(64))
    # Retain the original order, including parts for which no file row was created.
    receipt: Mapped[dict[str, object]] = mapped_column(JSON)


class RawFile(_Row, _Counts, Base):
    __tablename__ = "raw_file"
    __table_args__ = (
        UniqueConstraint("institution_id", "active_hash", name="uq_raw_active_file"),
        UniqueConstraint("file_path", name="uq_raw_file_path"),
        Index("ix_raw_file_batch", "batch_id", "id"),
        CheckConstraint("status <= 5 AND scan_complete <= 1", name="ck_raw_file_state"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL "
            "AND CHAR_LENGTH(TRIM(void_reason)) > 0)",
            name="ck_raw_file_void",
        ),
        _OPTIONS,
    )
    batch_id: Mapped[_Id] = mapped_column(ForeignKey("raw_import_batch.id"))
    institution_id: Mapped[_Id]
    file_name: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(16))
    file_path: Mapped[str] = mapped_column(String(512))
    file_size: Mapped[_Id]
    file_hash: Mapped[str] = mapped_column(CHAR(64))
    active_hash: Mapped[str | None] = mapped_column(
        CHAR(64), Computed("IF(voided_at IS NULL, file_hash, NULL)")
    )
    uploaded_by: Mapped[_Id]
    sheet_count: Mapped[_Count]
    scan_complete: Mapped[_Code]
    voided_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    voided_by: Mapped[_Id | None]
    void_reason: Mapped[str | None] = mapped_column(String(255))


class Sheet(_Row, _Counts, Base):
    __tablename__ = "raw_file_sheet"
    __table_args__ = (
        UniqueConstraint("file_id", "sheet_no", name="uq_raw_sheet_no"),
        CheckConstraint("sheet_no > 0 AND status <= 5 AND scan_complete <= 1", name="ck_raw_sheet"),
        _OPTIONS,
    )
    file_id: Mapped[_Id] = mapped_column(ForeignKey("raw_file.id"))
    sheet_no: Mapped[int] = mapped_column(INTEGER(unsigned=True))
    sheet_name: Mapped[str] = mapped_column(String(128))
    sheet_type: Mapped[str] = mapped_column(String(16))
    data_domain: Mapped[str | None] = mapped_column(String(255))
    header_row: Mapped[int | None]
    header_end_row: Mapped[int | None]
    headers: Mapped[list[list[str | None]] | None] = mapped_column(JSON(none_as_null=True))
    header_merges: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))
    data_start_row: Mapped[int | None]
    scan_complete: Mapped[_Code]


class ImportTask(_Row, Base):
    __tablename__ = "raw_import_task"
    __table_args__ = (
        Index("ix_raw_task_file", "file_id", "id"),
        Index("ix_raw_task_state", "status", "created_at"),
        Index("ix_raw_task_dispatch", "status", "next_dispatch_at"),
        Index("ix_raw_task_lease", "status", "lease_expires_at"),
        UniqueConstraint("celery_task_id", name="uq_raw_celery_task"),
        UniqueConstraint("active_file_id", name="uq_raw_running_file"),
        CheckConstraint(
            "task_type <= 2 AND status <= 5 AND scan_complete <= 1", name="ck_raw_task"
        ),
        _OPTIONS,
    )
    file_id: Mapped[_Id] = mapped_column(ForeignKey("raw_file.id"))
    active_file_id: Mapped[_Id | None] = mapped_column(
        Computed("IF(status IN (0,1), file_id, NULL)")
    )
    parent_task_id: Mapped[_Id | None]
    celery_task_id: Mapped[str] = mapped_column(String(64))
    triggered_by: Mapped[_Id | None]
    dispatch_attempts: Mapped[_Code]
    next_dispatch_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    last_confirmed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    task_type: Mapped[_Code]
    retry_count: Mapped[_Count]
    status: Mapped[_Code]
    total_rows: Mapped[_Id | None]
    success_rows: Mapped[_Count]
    failed_rows: Mapped[_Count]
    scan_complete: Mapped[_Code]
    current_sheet_name: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    finished_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class RawRecord(_Row, Base):
    __tablename__ = "raw_data_record"
    __table_args__ = (
        UniqueConstraint("sheet_id", "row_no", name="uq_raw_sheet_row"),
        Index("ix_raw_record_batch", "batch_id"),
        Index("ix_raw_record_file", "file_id"),
        CheckConstraint("row_no > 0 AND JSON_TYPE(raw_data) = 'ARRAY'", name="ck_raw_record"),
        _OPTIONS,
    )
    batch_id: Mapped[_Id] = mapped_column(ForeignKey("raw_import_batch.id"))
    file_id: Mapped[_Id] = mapped_column(ForeignKey("raw_file.id"))
    sheet_id: Mapped[_Id] = mapped_column(ForeignKey("raw_file_sheet.id"))
    task_id: Mapped[_Id] = mapped_column(ForeignKey("raw_import_task.id"))
    row_no: Mapped[int]
    raw_data: Mapped[list[str | None]] = mapped_column(JSON)
    cell_meta: Mapped[dict[str, object] | None] = mapped_column(JSON(none_as_null=True))


class ImportErrorRow(_Row, Base):
    __tablename__ = "raw_import_error"
    __table_args__ = (
        UniqueConstraint("sheet_id", "open_row_no", name="uq_raw_open_row"),
        Index("ix_raw_error_file", "file_id", "status"),
        CheckConstraint(
            "error_level BETWEEN 1 AND 3 AND severity IN (1,2) AND status <= 1",
            name="ck_raw_error_state",
        ),
        CheckConstraint(
            "error_level <> 3 OR (sheet_id IS NOT NULL AND row_no IS NOT NULL AND row_no > 0)",
            name="ck_raw_error_position",
        ),
        _OPTIONS,
    )
    file_id: Mapped[_Id] = mapped_column(ForeignKey("raw_file.id"))
    sheet_id: Mapped[_Id | None] = mapped_column(ForeignKey("raw_file_sheet.id"))
    task_id: Mapped[_Id] = mapped_column(ForeignKey("raw_import_task.id"))
    error_level: Mapped[int] = mapped_column(TINYINT(unsigned=True))
    severity: Mapped[int] = mapped_column(TINYINT(unsigned=True))
    error_stage: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str] = mapped_column(String(64))
    error_message: Mapped[str] = mapped_column(String(512))
    status: Mapped[_Code]
    row_no: Mapped[int | None]
    column_no: Mapped[int | None]
    open_row_no: Mapped[int | None] = mapped_column(
        Computed("IF(error_level=3 AND severity=1 AND status=0, row_no, NULL)")
    )
    resolved_task_id: Mapped[_Id | None]
    resolved_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
