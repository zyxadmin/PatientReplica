"""Append-only administrator operation history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261218_01"
down_revision = "20261217_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "operation_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("operator_id", sa.BigInteger(), nullable=False),
        sa.Column("operator_name", sa.String(50), nullable=False),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("request_id", sa.String(32), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint("event_id", name="uq_operation_logs_event_id"),
        sa.Index("ix_operation_logs_time", "created_at", "id"),
        sa.Index("ix_operation_logs_operator", "operator_id", "created_at", "id"),
        sa.Index("ix_operation_logs_action", "action", "created_at", "id"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
    )


def downgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Verify empty operation history online before downgrade")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM operation_logs LIMIT 1")) is not None:
        raise RuntimeError("Cannot drop populated operation history")
    op.drop_table("operation_logs")
