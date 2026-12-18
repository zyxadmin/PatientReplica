"""Create the medical institution directory without touching existing business tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261218_02"
down_revision = "20261218_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "medical_institution",
        sa.Column("id", mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column("institution_code", sa.String(32), nullable=False),
        sa.Column("institution_name", sa.String(128), nullable=False),
        sa.Column("institution_type", mysql.TINYINT(), nullable=False),
        sa.Column("hospital_grade", mysql.TINYINT()),
        sa.Column("province", sa.String(32)),
        sa.Column("city", sa.String(32)),
        sa.Column("contact_name", sa.String(64)),
        sa.Column("contact_phone", sa.String(32)),
        sa.Column("status", mysql.TINYINT(), nullable=False, server_default=sa.text("1")),
        sa.Column("remark", sa.String(255)),
        sa.Column(
            "created_at",
            mysql.DATETIME(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("institution_code", name="uq_medical_institution_code"),
        sa.UniqueConstraint("institution_name", name="uq_medical_institution_name"),
        sa.CheckConstraint("institution_type IN (1,2,3,4,5,6,7,8,99)", name="ck_institution_type"),
        sa.CheckConstraint("hospital_grade BETWEEN 1 AND 10", name="ck_institution_grade"),
        sa.CheckConstraint("status IN (0,1)", name="ck_institution_status"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
    )


def downgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Verify empty medical institution directory online before downgrade")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM medical_institution LIMIT 1")) is not None:
        raise RuntimeError("Cannot drop populated medical institution directory")
    op.drop_table("medical_institution")
