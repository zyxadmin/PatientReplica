"""Create the six ODS tables. Never import mutable application metadata here."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261218_03"
down_revision = "20261218_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "raw_import_batch",
        sa.Column("institution_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("batch_no", sa.String(length=40), nullable=False),
        sa.Column("batch_name", sa.String(length=128), nullable=True),
        sa.Column("created_by", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("data_start_date", sa.Date(), nullable=True),
        sa.Column("data_end_date", sa.Date(), nullable=True),
        sa.Column("remark", sa.String(length=255), nullable=True),
        sa.Column(
            "file_count", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("key_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("request_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("receipt", mysql.JSON(), nullable=False),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "status", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "total_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "success_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "failed_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint("data_start_date <= data_end_date", name="ck_raw_batch_dates"),
        sa.CheckConstraint("status <= 6", name="ck_raw_batch_status"),
        sa.ForeignKeyConstraint(
            ["institution_id"],
            ["medical_institution.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_no", name="uq_raw_batch_no"),
        sa.UniqueConstraint("created_by", "key_hash", name="uq_raw_batch_key"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_index("ix_raw_batch_created", "raw_import_batch", ["created_at", "id"], unique=False)
    op.create_index(
        "ix_raw_batch_org_created",
        "raw_import_batch",
        ["institution_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "raw_file",
        sa.Column("batch_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("institution_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=16), nullable=False),
        sa.Column("file_path", sa.String(length=512), nullable=False),
        sa.Column("file_size", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("file_hash", sa.CHAR(length=64), nullable=False),
        sa.Column(
            "active_hash",
            sa.CHAR(length=64),
            sa.Computed(
                "IF(voided_at IS NULL, file_hash, NULL)",
            ),
            nullable=True,
        ),
        sa.Column("uploaded_by", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column(
            "sheet_count", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "scan_complete",
            mysql.TINYINT(unsigned=True),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("voided_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("voided_by", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("void_reason", sa.String(length=255), nullable=True),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "status", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "total_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "success_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "failed_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint(
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL "
            "AND CHAR_LENGTH(TRIM(void_reason)) > 0)",
            name="ck_raw_file_void",
        ),
        sa.CheckConstraint("status <= 5 AND scan_complete <= 1", name="ck_raw_file_state"),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["raw_import_batch.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file_path", name="uq_raw_file_path"),
        sa.UniqueConstraint("institution_id", "active_hash", name="uq_raw_active_file"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_index("ix_raw_file_batch", "raw_file", ["batch_id", "id"], unique=False)
    op.create_table(
        "raw_file_sheet",
        sa.Column("file_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("sheet_no", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("sheet_name", sa.String(length=128), nullable=False),
        sa.Column("sheet_type", sa.String(length=16), nullable=False),
        sa.Column("data_domain", sa.String(length=255), nullable=True),
        sa.Column("header_row", sa.Integer(), nullable=True),
        sa.Column("header_end_row", sa.Integer(), nullable=True),
        sa.Column("headers", mysql.JSON(none_as_null=True), nullable=True),
        sa.Column("header_merges", mysql.JSON(none_as_null=True), nullable=True),
        sa.Column("data_start_row", sa.Integer(), nullable=True),
        sa.Column(
            "scan_complete",
            mysql.TINYINT(unsigned=True),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "status", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "total_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "success_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "failed_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint(
            "sheet_no > 0 AND status <= 5 AND scan_complete <= 1", name="ck_raw_sheet"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["raw_file.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file_id", "sheet_no", name="uq_raw_sheet_no"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_table(
        "raw_import_task",
        sa.Column("file_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column(
            "active_file_id",
            mysql.BIGINT(unsigned=True),
            sa.Computed(
                "IF(status IN (0,1), file_id, NULL)",
            ),
            nullable=True,
        ),
        sa.Column("parent_task_id", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("celery_task_id", sa.String(length=64), nullable=False),
        sa.Column(
            "task_type", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "retry_count", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "status", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("total_rows", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column(
            "success_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "failed_rows", mysql.BIGINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "scan_complete",
            mysql.TINYINT(unsigned=True),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("current_sheet_name", sa.String(length=128), nullable=True),
        sa.Column("started_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("finished_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "task_type <= 2 AND status <= 5 AND scan_complete <= 1", name="ck_raw_task"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["raw_file.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("active_file_id", name="uq_raw_running_file"),
        sa.UniqueConstraint("celery_task_id", name="uq_raw_celery_task"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_index("ix_raw_task_file", "raw_import_task", ["file_id", "id"], unique=False)
    op.create_index("ix_raw_task_state", "raw_import_task", ["status", "created_at"], unique=False)
    op.create_table(
        "raw_data_record",
        sa.Column("batch_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("file_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("sheet_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("task_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("raw_data", mysql.JSON(), nullable=False),
        sa.Column("cell_meta", mysql.JSON(none_as_null=True), nullable=True),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint("row_no > 0 AND JSON_TYPE(raw_data) = 'ARRAY'", name="ck_raw_record"),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["raw_import_batch.id"],
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["raw_file.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sheet_id"],
            ["raw_file_sheet.id"],
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["raw_import_task.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sheet_id", "row_no", name="uq_raw_sheet_row"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_index("ix_raw_record_batch", "raw_data_record", ["batch_id"], unique=False)
    op.create_index("ix_raw_record_file", "raw_data_record", ["file_id"], unique=False)
    op.create_table(
        "raw_import_error",
        sa.Column("file_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("sheet_id", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("task_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("error_level", mysql.TINYINT(unsigned=True), nullable=False),
        sa.Column("severity", mysql.TINYINT(unsigned=True), nullable=False),
        sa.Column("error_stage", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("error_message", sa.String(length=512), nullable=False),
        sa.Column(
            "status", mysql.TINYINT(unsigned=True), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("row_no", sa.Integer(), nullable=True),
        sa.Column("column_no", sa.Integer(), nullable=True),
        sa.Column(
            "open_row_no",
            sa.Integer(),
            sa.Computed(
                "IF(error_level=3 AND severity=1 AND status=0, row_no, NULL)",
            ),
            nullable=True,
        ),
        sa.Column("resolved_task_id", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("resolved_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "error_level <> 3 OR (sheet_id IS NOT NULL AND row_no IS NOT NULL AND row_no > 0)",
            name="ck_raw_error_position",
        ),
        sa.CheckConstraint(
            "error_level BETWEEN 1 AND 3 AND severity IN (1,2) AND status <= 1",
            name="ck_raw_error_state",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["raw_file.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sheet_id"],
            ["raw_file_sheet.id"],
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["raw_import_task.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sheet_id", "open_row_no", name="uq_raw_open_row"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mysql_engine="InnoDB",
    )
    op.create_index("ix_raw_error_file", "raw_import_error", ["file_id", "status"], unique=False)


def downgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Verify empty ODS tables online before downgrade")
    # MySQL DDL implicitly commits. Check every table before dropping any.
    tables = (
        "raw_import_error",
        "raw_data_record",
        "raw_import_task",
        "raw_file_sheet",
        "raw_file",
        "raw_import_batch",
    )
    for name in tables:
        if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {name} LIMIT 1")) is not None:
            raise RuntimeError("Cannot drop populated ODS tables")
    for name in tables:
        op.drop_table(name)
