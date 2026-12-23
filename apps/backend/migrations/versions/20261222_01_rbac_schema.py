"""Verify the legacy account before any RBAC DDL. Restore the backup on partial DDL."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

from migrations.rbac_20261222 import require_empty, selected_admin

revision = "20261222_01"
down_revision = "20261221_01"
branch_labels = None
depends_on = None

OPTIONS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def _entry_columns():
    return (
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500)),
        sa.Column("status", mysql.TINYINT(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "version", mysql.INTEGER(unsigned=True), nullable=False, server_default=sa.text("1")
        ),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
        ),
    )


def upgrade() -> None:
    selected_admin(op.get_bind(), lock=False)
    op.execute("""
        ALTER TABLE admin_users
        ADD COLUMN is_admin BOOL NOT NULL DEFAULT 0,
        ADD COLUMN version INT UNSIGNED NOT NULL DEFAULT 1,
        ADD CONSTRAINT ck_admin_users_is_admin CHECK (is_admin IN (0,1)),
        ADD INDEX ix_admin_users_active_admin (is_admin,status,id)
    """)
    op.create_table(
        "departments",
        *_entry_columns(),
        sa.UniqueConstraint("name", name="uq_departments_name"),
        sa.CheckConstraint("status IN (0,1)", name="ck_departments_status"),
        **OPTIONS,
    )
    op.create_table(
        "roles",
        *_entry_columns(),
        sa.Column("department_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], name="fk_roles_department"),
        sa.UniqueConstraint("department_id", "name", name="uq_roles_department_name"),
        sa.UniqueConstraint("id", "department_id", name="uq_roles_id_department"),
        sa.CheckConstraint("status IN (0,1)", name="ck_roles_status"),
        **OPTIONS,
    )
    op.create_table(
        "user_departments",
        sa.Column("user_id", sa.BigInteger(), primary_key=True),
        sa.Column("department_id", sa.BigInteger(), primary_key=True),
        sa.ForeignKeyConstraint(["user_id"], ["admin_users.id"], name="fk_ud_user"),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], name="fk_ud_department"),
        **OPTIONS,
    )
    op.create_index("ix_ud_department_user", "user_departments", ["department_id", "user_id"])
    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.BigInteger(), primary_key=True),
        sa.Column("department_id", sa.BigInteger(), primary_key=True),
        sa.Column("role_id", sa.BigInteger(), primary_key=True),
        sa.ForeignKeyConstraint(
            ["user_id", "department_id"],
            ["user_departments.user_id", "user_departments.department_id"],
            name="fk_ur_membership",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id", "department_id"],
            ["roles.id", "roles.department_id"],
            name="fk_ur_department_role",
        ),
        **OPTIONS,
    )
    op.create_index(
        "ix_ur_role_department_user", "user_roles", ["role_id", "department_id", "user_id"]
    )
    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "permission_code",
            mysql.VARCHAR(100, charset="ascii", collation="ascii_bin"),
            primary_key=True,
        ),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_rp_role", ondelete="CASCADE"),
        **OPTIONS,
    )


def downgrade() -> None:
    require_empty()
    for table in ("role_permissions", "user_roles", "user_departments", "roles", "departments"):
        op.drop_table(table)
    op.execute("""
        ALTER TABLE admin_users
        DROP INDEX ix_admin_users_active_admin,
        DROP CHECK ck_admin_users_is_admin,
        DROP COLUMN version, DROP COLUMN is_admin
    """)
